"""Lots FIFO, cessions, compteurs annuels et comptabilisation courante de l'impôt sur les plus-values.

Voir PLAN_belgian_taxes.md §4a (lots / cessions), §4b (compteurs et exonération complémentaire)
et §4c (comptabilisation cumulée sur l'année).

Principes :
- les lots et les cessions sont tenus pour TOUS les profils, taxés ou non (§1b) ;
- tous les montants d'argent sont des entiers en centimes, arrondis une seule fois par cession ;
- aucune fonction ne fait de db.commit() : l'appelant (buy_asset / sell_asset) commit le trade
  et toutes ses lignes de taxes en une seule transaction.
"""
import logging
from datetime import date, datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from api.db.models import Asset, TaxLot, TaxLotDisposal, TaxYear, UserAsset
from api.services.tax_math import round_half_up
from api.services.tax_rules_be import CGT_START, HISTORICAL_PRICE_OPTION_UNTIL, cgt_rules_for
from api.services.taxes import book_event, is_taxed, sum_events, tax_date_of, tax_year_of

logger = logging.getLogger(__name__)

# Tolérance sur les quantités (identique à trade.QUANTITY_EPSILON, qui la réexporte)
QUANTITY_EPSILON = 1e-8

# Tolérance relative : l'erreur des flottants grandit avec la quantité (1e-8 absolu ne suffit plus
# au-delà de ~1e8 unités) ; 1e-12 relatif reste très loin de toute quantité réelle
RELATIVE_EPSILON = 1e-12


def quantity_tolerance(qty: float) -> float:
    """Écart de quantité négligeable pour une quantité donnée."""
    return max(QUANTITY_EPSILON, abs(qty) * RELATIVE_EPSILON)

# Actifs sans lot : les monnaies ne sont pas des plus-values (le catalogue contient aussi du crypto, lui taxé)
NO_LOT_TYPES = ("currency", "fiat")


class MissingTaxLotError(RuntimeError):
    """Vente sans lot à consommer : on refuse plutôt que de taxer 100 % du produit."""


def _trade_datetime(trade) -> datetime:
    return trade.timestamp or datetime.now(timezone.utc)


def has_lots(asset) -> bool:
    """False pour les monnaies (aucun lot, aucune cession)."""
    return asset.type not in NO_LOT_TYPES


# ---------------------------------------------------------------------------
# Compteurs annuels (§4b)
# ---------------------------------------------------------------------------

def exemption_total_cents(row: TaxYear) -> int:
    """Exonération totale de l'année : base + complémentaire utilisable (réserve plafonnée)."""
    return row.exemption_base_eur_cents + min(row.compl_available_eur_cents, row.compl_cap_eur_cents)


def net_gain_cents(row: TaxYear) -> int:
    return row.cgt_gains_eur_cents - row.cgt_losses_eur_cents


def exemption_used_cents(row: TaxYear) -> int:
    return min(max(net_gain_cents(row), 0), exemption_total_cents(row))


def _compute_closing(row: TaxYear) -> tuple[int, int]:
    """(compl_used, compl_created) d'une année : la complémentaire est utilisée avant la base,
    et la nouvelle tranche = max(0, montant complémentaire de l'an prochain - base réellement utilisée)."""
    positive = max(net_gain_cents(row), 0)
    usable = min(row.compl_available_eur_cents, row.compl_cap_eur_cents)
    compl_used = min(positive, usable)
    base_used = min(positive - compl_used, row.exemption_base_eur_cents)
    next_compl = round(cgt_rules_for(row.year + 1)["complementary_eur"] * 100)

    return compl_used, max(0, next_compl - base_used)


def _next_available(row: TaxYear) -> int:
    """Réserve complémentaire au 1er janvier de l'année suivante, d'après une année clôturée."""
    return row.compl_available_eur_cents - row.compl_used_eur_cents + row.compl_created_eur_cents


def _close_year(row: TaxYear) -> int:
    """Clôture une année (idempotent) et renvoie la réserve complémentaire de l'année suivante."""
    if not row.closed:
        row.compl_used_eur_cents, row.compl_created_eur_cents = _compute_closing(row)
        row.closed = True

    return _next_available(row)


def _new_year_row(db: Session, user_id: int, year: int, compl_available: int) -> TaxYear:
    rules = cgt_rules_for(year)
    row = TaxYear(
        user_id=user_id,
        year=year,
        exemption_base_eur_cents=round(rules["exemption_eur"] * 100),
        compl_available_eur_cents=compl_available,
        compl_cap_eur_cents=round(rules["complementary_cap_eur"] * 100),
        closed=False,
    )
    db.add(row)
    db.flush()

    return row


def get_or_create_tax_year(db: Session, user_id: int, year: int) -> TaxYear:
    """Ligne d'une année, créée paresseusement ; sa création clôture les années précédentes (§4b).

    Une année sans aucune opération entre deux années actives reçoit quand même sa ligne
    (clôturée), pour que les tranches complémentaires se transmettent sans trou.
    """
    row = db.get(TaxYear, (user_id, year))

    if row is not None:
        return row

    previous = (
        db.query(TaxYear)
        .filter(TaxYear.user_id == user_id, TaxYear.year < year)
        .order_by(TaxYear.year.desc())
        .first()
    )

    if previous is None:
        return _new_year_row(db, user_id, year, 0)

    available = _close_year(previous)

    for gap_year in range(previous.year + 1, year):
        gap = _new_year_row(db, user_id, gap_year, available)
        available = _close_year(gap)

    return _new_year_row(db, user_id, year, available)


def add_tob_to_year(db: Session, user_id: int, year: int, eur_cents: int) -> None:
    """Met à jour le compteur de TOB de l'année (dans la transaction du trade)."""
    row = get_or_create_tax_year(db, user_id, year)
    row.tob_owed_eur_cents += eur_cents


def recompute_tax_year(db: Session, user_id: int, year: int) -> TaxYear:
    """Reconstruit les compteurs d'une année depuis les cessions taxées et le registre (contrôle de cohérence)."""
    row = get_or_create_tax_year(db, user_id, year)
    db.flush()

    disposals = (
        db.query(TaxLotDisposal)
        .filter(TaxLotDisposal.user_id == user_id, TaxLotDisposal.tax_year == year, TaxLotDisposal.taxed.is_(True))
        .all()
    )
    row.cgt_gains_eur_cents = sum(d.gain_eur_cents for d in disposals if d.gain_eur_cents > 0)
    row.cgt_losses_eur_cents = sum(-d.gain_eur_cents for d in disposals if d.gain_eur_cents < 0)

    rules = cgt_rules_for(year)
    previous = (
        db.query(TaxYear)
        .filter(TaxYear.user_id == user_id, TaxYear.year < year)
        .order_by(TaxYear.year.desc())
        .first()
    )
    row.compl_available_eur_cents = _next_available(previous) if previous is not None else 0
    row.exemption_base_eur_cents = round(rules["exemption_eur"] * 100)
    row.compl_cap_eur_cents = round(rules["complementary_cap_eur"] * 100)

    if row.closed:
        row.compl_used_eur_cents, row.compl_created_eur_cents = _compute_closing(row)
    else:
        row.compl_used_eur_cents = 0
        row.compl_created_eur_cents = 0

    row.cgt_due_eur_cents = _due_cents(row)
    row.cgt_booked_eur_cents = sum_events(db, user_id, include=("CGT", "CGT_ADJ"), year=year)
    row.tob_owed_eur_cents = sum_events(db, user_id, include=("TOB",), year=year)
    db.flush()

    return row


def _due_cents(row: TaxYear) -> int:
    rate = cgt_rules_for(row.year)["rate"]
    excess = max(0, net_gain_cents(row) - exemption_total_cents(row))

    return round_half_up(rate * excess / 100)


# ---------------------------------------------------------------------------
# Lots et cessions (§4a)
# ---------------------------------------------------------------------------

def record_buy(db: Session, user, asset, trade, usd_per_eur: float, step_up_unit_eur: float | None = None):
    """Crée le lot FIFO d'un achat (tous profils). Renvoie le lot, None pour une monnaie.

    `step_up_unit_eur` : valeur unitaire au 31/12/2025 en EUR, pour un lot acquis avant 2026
    (utilisé par le script de rattrapage) ; le coût d'achat réel est alors gardé dans
    historical_unit_cost_eur (option valable jusqu'en 2030).
    """
    if not has_lots(asset):
        return None

    db.flush()  # attribue trade.id et trade.timestamp
    unit_cost_eur = trade.price / usd_per_eur
    lot = TaxLot(
        user_id=user.id,
        asset_id=asset.id,
        buy_trade_id=trade.id,
        acquired_at=_trade_datetime(trade),
        qty_initial=trade.quantity,
        qty_remaining=trade.quantity,
        unit_cost_usd=trade.price,
        usd_per_eur=usd_per_eur,
        unit_cost_eur=step_up_unit_eur if step_up_unit_eur is not None else unit_cost_eur,
        historical_unit_cost_eur=unit_cost_eur if step_up_unit_eur is not None else None,
        stepped_up=step_up_unit_eur is not None,
    )
    db.add(lot)
    db.flush()

    return lot


def _disposal_amounts(lot: TaxLot, take: float, price: float, usd_per_eur: float, sold_on: date) -> tuple[int, int, int]:
    """(produit, coût effectif, plus-value) en centimes pour `take` unités d'un lot (§4a).

    Lot avec step-up : base = valeur au 31/12/2025 ; si le coût historique est plus élevé il peut
    ramener la plus-value à zéro (jamais créer une moins-value), jusqu'au 31/12/2030.
    Une vente antérieure à l'entrée en vigueur de l'impôt n'est pas imposable : coût historique réel.
    """
    proceeds = round_half_up(take * price / usd_per_eur)
    basis = round_half_up(take * lot.unit_cost_eur)

    if not lot.stepped_up or lot.historical_unit_cost_eur is None:
        return proceeds, basis, proceeds - basis

    historical = round_half_up(take * lot.historical_unit_cost_eur)

    if sold_on < CGT_START:
        return proceeds, historical, proceeds - historical

    if historical > basis and sold_on <= HISTORICAL_PRICE_OPTION_UNTIL and proceeds >= basis:
        cost = min(proceeds, historical)

        return proceeds, cost, proceeds - cost

    return proceeds, basis, proceeds - basis


def record_sell(db: Session, user, asset, trade, usd_per_eur: float, taxed: bool | None = None,
                strict: bool | None = None) -> list[TaxLotDisposal]:
    """Consomme les plus anciens lots (FIFO) et écrit une cession par lot touché.

    `taxed` : par défaut, le régime du profil à l'instant de la vente ; le rattrapage passe False.
    Les compteurs annuels ne sont mis à jour que pour une cession taxée.
    `strict` (par défaut = taxed) : lots insuffisants -> MissingTaxLotError. Un profil non taxé n'est
    jamais bloqué par la comptabilité fiscale : la partie sans lot est seulement journalisée.
    Le rattrapage passe strict=True pour signaler un historique incomplet.
    """
    if not has_lots(asset):
        return []

    db.flush()

    if taxed is None:
        taxed = is_taxed(user)

    if strict is None:
        strict = taxed

    sold_at = _trade_datetime(trade)
    year = tax_year_of(sold_at)
    tolerance = quantity_tolerance(trade.quantity)
    lots = (
        db.query(TaxLot)
        .filter(TaxLot.user_id == user.id, TaxLot.asset_id == asset.id, TaxLot.qty_remaining > QUANTITY_EPSILON)
        .order_by(TaxLot.acquired_at, TaxLot.id)
        .all()
    )
    needed = trade.quantity
    disposals = []

    for lot in lots:
        if needed <= tolerance:
            break

        take = min(lot.qty_remaining, needed)
        proceeds, cost, gain = _disposal_amounts(lot, take, trade.price, usd_per_eur, tax_date_of(sold_at))
        disposal = TaxLotDisposal(
            user_id=user.id,
            sell_trade_id=trade.id,
            lot_id=lot.id,
            asset_id=asset.id,
            tax_year=year,
            qty=take,
            proceeds_eur_cents=proceeds,
            cost_eur_cents=cost,
            gain_eur_cents=gain,
            taxed=taxed,
        )
        db.add(disposal)
        disposals.append(disposal)

        lot.qty_remaining -= take
        needed -= take

        # Reliquat négligeable (arrondi du bouton Max) : le lot est clos
        if lot.qty_remaining < quantity_tolerance(lot.qty_initial):
            lot.qty_remaining = 0.0

    if needed > tolerance:
        message = (
            f"Aucun lot à consommer pour vendre {needed:g} {asset.symbol} (profil {user.id}) : "
            "lancer d'abord api.scripts.build_tax_lots"
        )

        if strict:
            raise MissingTaxLotError(message)

        logger.warning("%s (profil non taxé : vente acceptée)", message)

    db.flush()

    if taxed and disposals:
        row = get_or_create_tax_year(db, user.id, year)

        for disposal in disposals:
            if disposal.gain_eur_cents > 0:
                row.cgt_gains_eur_cents += disposal.gain_eur_cents
            else:
                row.cgt_losses_eur_cents += -disposal.gain_eur_cents

        db.flush()

    return disposals


def book_cgt_ytd(db: Session, user, trade, usd_per_eur: float) -> float:
    """Comptabilisation cumulée de l'année après une vente (§4c). Renvoie le montant inscrit par cette vente (EUR).

    dû = 10 % x max(0, net - exonération totale) ; l'écart avec ce qui est déjà inscrit devient une
    ligne CGT (+) ou CGT_ADJ (-) au registre. La trésorerie ne bouge pas.
    """
    year = tax_year_of(_trade_datetime(trade))
    row = get_or_create_tax_year(db, user.id, year)
    due = _due_cents(row)
    delta = due - row.cgt_booked_eur_cents
    row.cgt_due_eur_cents = due

    if delta == 0:
        return 0.0

    net = net_gain_cents(row)
    book_event(
        db, user.id, "CGT" if delta > 0 else "CGT_ADJ", delta, usd_per_eur, year,
        trade_id=trade.id, asset_id=trade.asset_id, base_usd=net / 100 * usd_per_eur,
        rate=cgt_rules_for(year)["rate"],
        details={
            "net_gain_eur_cents": net,
            "exemption_total_eur_cents": exemption_total_cents(row),
            "due_eur_cents": due,
        },
    )
    row.cgt_booked_eur_cents += delta
    db.flush()

    return delta / 100


# ---------------------------------------------------------------------------
# Rapprochement lots / avoirs
# ---------------------------------------------------------------------------

def lot_holding_gaps(db: Session, user_id: int | None = None) -> list[dict]:
    """Écarts entre Σ qty_remaining des lots et user_assets.quantity, par (profil, actif).

    gap < 0 : les lots couvrent MOINS que ce qui est détenu ; une vente taxée de la totalité
    serait refusée (MissingTaxLotError). gap > 0 : lots en trop (sans effet sur les ventes).
    Les monnaies (sans lot) sont ignorées.
    """
    lots_query = (
        db.query(TaxLot.user_id, TaxLot.asset_id, func.sum(TaxLot.qty_remaining))
        .group_by(TaxLot.user_id, TaxLot.asset_id)
    )
    held_query = db.query(UserAsset.user_id, UserAsset.asset_id, UserAsset.quantity)

    if user_id is not None:
        lots_query = lots_query.filter(TaxLot.user_id == user_id)
        held_query = held_query.filter(UserAsset.user_id == user_id)

    lots = {(uid, aid): qty or 0.0 for uid, aid, qty in lots_query.all()}
    held = {(uid, aid): qty or 0.0 for uid, aid, qty in held_query.all()}
    assets = {a.id: a for a in db.query(Asset).all()}
    gaps = []

    for key in sorted(set(lots) | set(held)):
        asset = assets.get(key[1])

        if asset is None or not has_lots(asset):
            continue

        lots_qty = lots.get(key, 0.0)
        held_qty = held.get(key, 0.0)
        gap = lots_qty - held_qty

        if abs(gap) > quantity_tolerance(max(lots_qty, held_qty)):
            gaps.append({
                "user_id": key[0],
                "asset_id": key[1],
                "symbol": asset.symbol,
                "lots_qty": lots_qty,
                "held_qty": held_qty,
                "gap": gap,
            })

    return gaps
