"""Taxes belges : registre des taxes dues (tax_events), TOB, totaux.

Principe (PLAN_belgian_taxes.md §1c) : une taxe n'ajoute JAMAIS que une ligne au registre ;
la trésorerie ne bouge que lors d'un règlement explicite. Tous les montants d'argent sont
des entiers en centimes. Les fonctions d'écriture n'appellent pas db.commit() : l'appelant
(buy_asset / sell_asset) commit le trade et ses lignes de taxes en une seule transaction.
"""
import json
import logging
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from api.db.db import begin_immediate
from api.db.models import (
    Asset, TaxEvent, TaxGuard, TaxLot, TaxLotDisposal, TaxYear, Trade, User, UserAsset, TAX_EVENT_TYPES,
)
from api.services import fx
from api.services.tax_math import cents_to_eur, round_half_up, tob_eur_cents
from api.services.tax_rules_be import tob_rule

logger = logging.getLogger(__name__)

TAX_REGIME_BE = "BE"

# Types d'actifs sans TOB (pas de bourse reconnue / pas de titre)
NO_TOB_TYPES = ("crypto", "currency", "fiat")

# L'année fiscale belge suit l'heure de Bruxelles, pas l'heure UTC stockée en base
TAX_TIMEZONE = ZoneInfo("Europe/Brussels")


def tax_date_of(dt: datetime | None = None) -> date:
    """Date à Bruxelles d'un instant (naïf = UTC, comme en base) ; maintenant si None."""
    if dt is None:
        dt = datetime.now(timezone.utc)
    elif dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    return dt.astimezone(TAX_TIMEZONE).date()


def tax_year_of(dt: datetime | None = None) -> int:
    """Année fiscale d'un instant : un trade du 1er janvier à 00:30 à Bruxelles compte pour la nouvelle année."""
    return tax_date_of(dt).year


def is_taxed(user) -> bool:
    return getattr(user, "tax_regime", None) == TAX_REGIME_BE


def tob_category_for(asset) -> str:
    """Catégorie de TOB d'un actif : la colonne explicite, sinon déduite du type."""
    if asset.tob_category:
        return asset.tob_category

    return "none" if asset.type in NO_TOB_TYPES else "stock"


def last_stored_rate(db: Session) -> float | None:
    """Dernier taux EUR/USD enregistré sur un trade (survit à un redémarrage, contrairement au cache de fx)."""
    row = (
        db.query(Trade.usd_per_eur)
        .filter(Trade.usd_per_eur.isnot(None), Trade.usd_per_eur > 0)
        .order_by(Trade.id.desc())
        .first()
    )

    return row[0] if row is not None else None


def get_rate_or_503(db: Session | None = None) -> float:
    """Taux USD par EUR. Si Frankfurter est injoignable et qu'aucun taux n'est en mémoire (backend
    redémarré pendant la panne), repli sur le dernier taux enregistré en base quand `db` est fourni :
    sans ça, plus aucun trade ni stop-loss ne passerait. 503 seulement si la base n'en a aucun.
    """
    try:
        return fx.get_usd_per_eur()
    except fx.FxRateUnavailable as e:
        stored = last_stored_rate(db) if db is not None else None

        if stored is not None:
            logger.warning("Taux EUR/USD indisponible (%s) : repli sur le dernier taux enregistré %s", e, stored)

            return stored

        raise HTTPException(status_code=503, detail=f"Taux EUR/USD indisponible, trade refusé : {e}")


def book_event(db: Session, user_id: int, tax_type: str, amount_eur_cents: int, usd_per_eur: float,
               tax_year: int, trade_id=None, asset_id=None, base_usd=None, rate=None,
               source=None, request_id=None, details=None) -> TaxEvent:
    """Ajoute une ligne au registre (sans commit). L'équivalent USD est calculé au taux donné."""
    if tax_type not in TAX_EVENT_TYPES:
        raise ValueError(f"Type de taxe inconnu : {tax_type}")

    event = TaxEvent(
        user_id=user_id,
        trade_id=trade_id,
        asset_id=asset_id,
        tax_type=tax_type,
        amount_eur_cents=amount_eur_cents,
        amount_usd_cents=round_half_up(amount_eur_cents / 100 * usd_per_eur),
        usd_per_eur=usd_per_eur,
        base_usd=base_usd,
        rate=rate,
        tax_year=tax_year,
        source=source,
        request_id=request_id,
        details=json.dumps(details) if details is not None else None,
        created_at=datetime.now(timezone.utc),
    )
    db.add(event)

    return event


def book_tob(db: Session, user, asset, trade, gross_usd: float, usd_per_eur: float):
    """Inscrit la TOB d'un trade au registre. Retourne (eur, usd) ou None si rien à inscrire.

    `trade` doit déjà avoir un id (db.flush() par l'appelant).
    """
    if not is_taxed(user):
        return None

    category = tob_category_for(asset)
    rule = tob_rule(category)

    if rule["rate"] == 0:
        return None

    eur_cents, usd_cents = tob_eur_cents(gross_usd, category, usd_per_eur)

    if eur_cents == 0:
        return None

    year = tax_year_of(trade.timestamp)
    event = book_event(
        db, user.id, "TOB", eur_cents, usd_per_eur, year,
        trade_id=trade.id, asset_id=asset.id, base_usd=gross_usd, rate=rule["rate"],
        details={"category": category, "side": trade.side},
    )
    event.amount_usd_cents = usd_cents

    return cents_to_eur(eur_cents), cents_to_eur(usd_cents)


def sum_events(db: Session, user_id: int, *, include=None, exclude=None, year=None) -> int:
    """Somme des montants EUR (en centimes) du registre, filtrable par type et par année."""
    query = db.query(func.coalesce(func.sum(TaxEvent.amount_eur_cents), 0)).filter(TaxEvent.user_id == user_id)

    if include is not None:
        query = query.filter(TaxEvent.tax_type.in_(include))

    if exclude is not None:
        query = query.filter(TaxEvent.tax_type.notin_(exclude))

    if year is not None:
        query = query.filter(TaxEvent.tax_year == year)

    return int(query.scalar())


def get_totals(db: Session, user_id: int) -> dict:
    """Totaux calculés à la volée (jamais stockés) : dû, réglé, restant dû, ventilation par taxe."""
    booked = sum_events(db, user_id, exclude=("SETTLEMENT",))
    settled = -sum_events(db, user_id, include=("SETTLEMENT",))

    by_type = {}
    rows = (
        db.query(TaxEvent.tax_type, func.sum(TaxEvent.amount_eur_cents))
        .filter(TaxEvent.user_id == user_id, TaxEvent.tax_type != "SETTLEMENT")
        .group_by(TaxEvent.tax_type)
        .all()
    )

    for tax_type, cents in rows:
        by_type[tax_type] = cents_to_eur(int(cents))

    return {
        "booked_eur": cents_to_eur(booked),
        "settled_eur": cents_to_eur(settled),
        "outstanding_eur": cents_to_eur(booked - settled),
        "by_type": by_type,
    }


def tob_response_fields(db: Session, user_id: int) -> dict:
    """Champs ajoutés aux réponses /api/buy et /api/sell (les champs existants ne changent pas)."""
    tob = db.info.get("tob")

    return {
        "tob_eur": tob[0] if tob else 0.0,
        "tob_usd": tob[1] if tob else 0.0,
        "taxes_owed_total_eur": get_totals(db, user_id)["outstanding_eur"],
    }


def usd_per_eur_or_none():
    """Taux actuel pour l'affichage, None si indisponible (ne bloque jamais une consultation)."""
    try:
        return fx.get_usd_per_eur()
    except fx.FxRateUnavailable:
        return None


SETTLE_SOURCES = ("frontend", "discord", "api")
USD_ASSET_ID = 4


def get_user_or_404(db: Session, user_id: int):
    user = db.query(User).filter(User.id == user_id).first()

    if user is None:
        raise HTTPException(status_code=404, detail="Profil introuvable")

    return user


def _iso(dt) -> str | None:
    """ISO 8601 avec fuseau : la base stocke de l'UTC sans fuseau, que le navigateur lirait comme de l'heure locale."""
    if dt is None:
        return None

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    return dt.isoformat()


def _per_year_rows(db: Session, user_id: int) -> dict:
    """{année: [dû inscrit, réglé]} en centimes, tout l'historique du profil."""
    rows = (
        db.query(TaxEvent.tax_year, TaxEvent.tax_type, func.sum(TaxEvent.amount_eur_cents))
        .filter(TaxEvent.user_id == user_id)
        .group_by(TaxEvent.tax_year, TaxEvent.tax_type)
        .all()
    )
    years = {}

    for tax_year, tax_type, cents in rows:
        entry = years.setdefault(tax_year, [0, 0])

        if tax_type == "SETTLEMENT":
            entry[1] -= int(cents)
        else:
            entry[0] += int(cents)

    return years


def _year_counters(row: TaxYear) -> dict:
    """Compteurs d'une année + valeurs dérivées (plan §4b), en euros."""
    net = row.cgt_gains_eur_cents - row.cgt_losses_eur_cents
    compl_usable = min(row.compl_available_eur_cents, row.compl_cap_eur_cents)
    total = row.exemption_base_eur_cents + compl_usable
    used = min(max(net, 0), total)
    compl_used = row.compl_used_eur_cents if row.closed else min(max(net, 0), compl_usable)

    return {
        "year": row.year,
        "gains_eur": cents_to_eur(row.cgt_gains_eur_cents),
        "losses_eur": cents_to_eur(row.cgt_losses_eur_cents),
        "net_gain_eur": cents_to_eur(net),
        "exemption_total_eur": cents_to_eur(total),
        "exemption_used_eur": cents_to_eur(used),
        "exemption_remaining_eur": cents_to_eur(total - used),
        "compl_available_eur": cents_to_eur(row.compl_available_eur_cents),
        "compl_used_eur": cents_to_eur(compl_used),
        "cgt_due_eur": cents_to_eur(row.cgt_due_eur_cents),
        "cgt_booked_eur": cents_to_eur(row.cgt_booked_eur_cents),
        "tob_owed_eur": cents_to_eur(row.tob_owed_eur_cents),
        "closed": bool(row.closed),
    }


def _cash_usd(db: Session, user_id: int) -> float:
    row = db.query(UserAsset).filter(UserAsset.user_id == user_id, UserAsset.asset_id == USD_ASSET_ID).first()

    return row.quantity if row is not None and row.quantity is not None else 0.0


def get_tax_summary(db: Session, user_id: int, year: int | None = None) -> dict:
    """Réponse de GET /taxes (contrat TAX_API_CONTRACT).

    `year` ne filtre que by_year, years et settlements ; les totaux, by_type et by_asset
    restent sur tout l'historique.
    """
    user = get_user_or_404(db, user_id)
    totals = get_totals(db, user_id)
    rate = usd_per_eur_or_none()
    cash = _cash_usd(db, user_id)
    outstanding = totals["outstanding_eur"]
    # Même arrondi que settle_taxes (demi supérieur, en centimes) : sinon, pile sur un demi-centime,
    # le bouton serait actif et le serveur refuserait le paiement
    outstanding_usd_cents = round_half_up(outstanding * rate) if rate is not None else None
    outstanding_usd = cents_to_eur(outstanding_usd_cents) if outstanding_usd_cents is not None else None

    if outstanding <= 0:
        can_settle = True
    else:
        can_settle = outstanding_usd_cents is not None and round_half_up(cash) >= outstanding_usd_cents

    by_year = []

    for tax_year, (booked, settled) in sorted(_per_year_rows(db, user_id).items()):
        if year is not None and tax_year != year:
            continue

        by_year.append({
            "year": tax_year,
            "booked_eur": cents_to_eur(booked),
            "settled_eur": cents_to_eur(settled),
            "outstanding_eur": cents_to_eur(booked - settled),
        })

    asset_rows = (
        db.query(TaxEvent.asset_id, Asset.symbol, func.sum(TaxEvent.amount_eur_cents).label("total"))
        .join(Asset, Asset.id == TaxEvent.asset_id)
        .filter(TaxEvent.user_id == user_id, TaxEvent.tax_type != "SETTLEMENT", TaxEvent.asset_id.isnot(None))
        .group_by(TaxEvent.asset_id, Asset.symbol)
        .order_by(func.sum(TaxEvent.amount_eur_cents).desc(), Asset.symbol)
        .all()
    )
    by_asset = [
        {"asset_id": asset_id, "symbol": symbol, "booked_eur": cents_to_eur(int(total))}
        for asset_id, symbol, total in asset_rows
    ]

    year_query = db.query(TaxYear).filter(TaxYear.user_id == user_id)

    if year is not None:
        year_query = year_query.filter(TaxYear.year == year)

    years = [_year_counters(row) for row in year_query.order_by(TaxYear.year).all()]

    settlement_query = db.query(TaxEvent).filter(TaxEvent.user_id == user_id, TaxEvent.tax_type == "SETTLEMENT")

    if year is not None:
        settlement_query = settlement_query.filter(TaxEvent.tax_year == year)

    settlements = [
        {
            "created_at": _iso(e.created_at),
            "tax_year": e.tax_year,
            "amount_eur": cents_to_eur(-e.amount_eur_cents),
            "amount_usd": cents_to_eur(-e.amount_usd_cents),
            "usd_per_eur": e.usd_per_eur,
            "source": e.source,
        }
        for e in settlement_query.order_by(TaxEvent.id.desc()).all()
    ]

    return {
        # nom du profil : évite au bot un GET /api/profiles/{id} (tous les prix) juste pour l'afficher
        "profile_name": user.name,
        "tax_regime": user.tax_regime,
        "usd_per_eur_now": rate,
        "cash_usd": round(cash, 2),
        "can_settle": can_settle,
        "booked_eur": totals["booked_eur"],
        "settled_eur": totals["settled_eur"],
        "outstanding_eur": outstanding,
        "outstanding_usd": outstanding_usd,
        "by_type": totals["by_type"],
        "by_year": by_year,
        "by_asset": by_asset,
        "years": years,
        "settlements": settlements,
    }


def list_events(db: Session, user_id: int, year=None, tax_type=None, symbol=None, limit=50, offset=0) -> dict:
    """Lignes du registre, plus récentes d'abord, paginées et filtrables."""
    query = (
        db.query(TaxEvent, Asset.symbol)
        .outerjoin(Asset, Asset.id == TaxEvent.asset_id)
        .filter(TaxEvent.user_id == user_id)
    )

    if year is not None:
        query = query.filter(TaxEvent.tax_year == year)

    if tax_type:
        query = query.filter(TaxEvent.tax_type == tax_type)

    if symbol:
        query = query.filter(Asset.symbol == symbol)

    total = query.count()
    rows = query.order_by(TaxEvent.id.desc()).offset(offset).limit(limit).all()
    items = []

    for e, sym in rows:
        items.append({
            "id": e.id,
            "created_at": _iso(e.created_at),
            "tax_type": e.tax_type,
            "tax_year": e.tax_year,
            "symbol": sym,
            "trade_id": e.trade_id,
            "base_usd": e.base_usd,
            "rate": e.rate,
            "amount_eur": cents_to_eur(e.amount_eur_cents),
            "amount_usd": cents_to_eur(e.amount_usd_cents),
            "usd_per_eur": e.usd_per_eur,
            "source": e.source,
        })

    return {"total": total, "items": items}


def list_disposals(db: Session, user_id: int, year=None) -> dict:
    """Cessions (une ligne par lot consommé), plus récentes d'abord."""
    query = (
        db.query(TaxLotDisposal, Trade.timestamp, Asset.symbol)
        .join(Trade, Trade.id == TaxLotDisposal.sell_trade_id)
        .join(Asset, Asset.id == TaxLotDisposal.asset_id)
        .filter(TaxLotDisposal.user_id == user_id)
    )

    if year is not None:
        query = query.filter(TaxLotDisposal.tax_year == year)

    items = []

    for d, timestamp, sym in query.order_by(Trade.timestamp.desc(), TaxLotDisposal.id.desc()).all():
        items.append({
            "date": _iso(timestamp),
            "symbol": sym,
            "qty": d.qty,
            "proceeds_eur": cents_to_eur(d.proceeds_eur_cents),
            "cost_eur": cents_to_eur(d.cost_eur_cents),
            "gain_eur": cents_to_eur(d.gain_eur_cents),
            "taxed": bool(d.taxed),
            "tax_year": d.tax_year,
        })

    return {"items": items}


def set_tax_regime(db: Session, user, regime) -> dict:
    """Active ("BE") ou désactive (None) le régime ; une ligne REGIME_CHANGE (0 €) seulement si la valeur change."""
    if regime is not None and regime != TAX_REGIME_BE:
        raise HTTPException(status_code=400, detail=f"Régime fiscal inconnu : {regime!r} (attendu \"BE\" ou null)")

    rate = usd_per_eur_or_none()  # appel réseau avant de prendre le verrou
    begin_immediate(db)  # lecture puis écriture : verrou d'écriture d'abord (voir db.begin_immediate)

    if user.tax_regime == regime:
        return {"tax_regime": regime, "changed": False}

    previous = user.tax_regime
    user.tax_regime = regime
    event = book_event(
        db, user.id, "REGIME_CHANGE", 0, rate or 1.0, tax_year_of(),
        details={"from": previous, "to": regime},
    )
    event.usd_per_eur = rate
    db.commit()

    return {"tax_regime": regime, "changed": True}


def _find_settlement(db: Session, user_id: int, request_id: str):
    """Première ligne SETTLEMENT d'un règlement (elle porte le résultat complet dans `details`)."""
    return (
        db.query(TaxEvent)
        .filter(TaxEvent.user_id == user_id, TaxEvent.tax_type == "SETTLEMENT", TaxEvent.request_id == request_id)
        .first()
    )


def _replayed(event: TaxEvent) -> dict:
    result = json.loads(event.details)["result"]
    result["already_processed"] = True

    return result


def _allocate(per_year: dict, amount_cents: int, paying: bool) -> list:
    """Répartit le montant sur les années, la plus ancienne en premier : [(année, centimes)]."""
    allocation = []
    remaining = amount_cents

    for year, outstanding in sorted(per_year.items()):
        if remaining <= 0:
            break

        room = outstanding if paying else -outstanding

        if room <= 0:
            continue

        part = min(room, remaining)
        allocation.append((year, part))
        remaining -= part

    return allocation


def settle_taxes(db: Session, user, expected_outstanding_eur: float, amount_eur, source: str, request_id: str) -> dict:
    """Règle (ou encaisse, si crédit) des taxes : plan §5b. Commit lui-même ; atomique et idempotent.

    La transaction est ouverte en BEGIN IMMEDIATE (verrou d'écriture pris avant de lire le dû).
    Aucun Trade n'est créé : la trésorerie USD bouge, le registre reçoit une ligne SETTLEMENT par année.
    """
    user_id = user.id

    if not request_id:
        raise HTTPException(status_code=400, detail="request_id obligatoire")

    # Taux récupéré AVANT de prendre le verrou d'écriture : l'appel réseau (jusqu'à 5 s) ne bloque
    # pas les autres écrivains. Pas de repli sur un taux en base ici : un règlement peut attendre.
    # L'absence de taux n'est signalée qu'après les contrôles (un rejeu idempotent passe sans taux).
    rate = usd_per_eur_or_none()
    begin_immediate(db)

    try:
        get_user_or_404(db, user_id)
        previous = _find_settlement(db, user_id, request_id)

        if previous is not None:
            result = _replayed(previous)
            db.rollback()

            return result

        per_year_rows = _per_year_rows(db, user_id)
        per_year = {year: booked - settled for year, (booked, settled) in per_year_rows.items()}
        outstanding = sum(per_year.values())

        if outstanding != round_half_up(expected_outstanding_eur):
            raise HTTPException(status_code=409, detail={
                "message": "Le montant dû a changé depuis son affichage",
                "outstanding_eur": cents_to_eur(outstanding),
            })

        if outstanding == 0:
            raise HTTPException(status_code=400, detail="Aucune taxe à régler : rien n'est dû")

        paying = outstanding > 0

        if amount_eur is None:
            amount_cents = abs(outstanding)
        else:
            amount_cents = round_half_up(amount_eur)

            if amount_cents <= 0:
                raise HTTPException(status_code=400, detail="Le montant doit être strictement positif")

            if amount_cents > abs(outstanding):
                raise HTTPException(
                    status_code=400,
                    detail=f"Montant supérieur au solde ({cents_to_eur(abs(outstanding)):.2f} EUR)",
                )

        if rate is None:
            raise HTTPException(status_code=503, detail="Taux EUR/USD indisponible, règlement refusé : réessayer plus tard")

        usd_cents = round_half_up(amount_cents / 100 * rate)
        cash_row = (
            db.query(UserAsset).filter(UserAsset.user_id == user_id, UserAsset.asset_id == USD_ASSET_ID).first()
        )
        cash_before_cents = round_half_up(cash_row.quantity or 0.0) if cash_row is not None else 0
        cash_before = cents_to_eur(cash_before_cents)

        if paying and usd_cents > cash_before_cents:
            raise HTTPException(
                status_code=400,
                detail=f"insufficient cash: ${cents_to_eur(usd_cents):.2f} needed, ${cash_before:.2f} available",
            )

        if cash_row is None:
            cash_row = UserAsset(user_id=user_id, asset_id=USD_ASSET_ID, quantity=0.0)
            db.add(cash_row)

        cash_after = round(cash_before - cents_to_eur(usd_cents) if paying else cash_before + cents_to_eur(usd_cents), 2)
        cash_row.quantity = cash_after

        allocation = _allocate(per_year, amount_cents, paying)
        sign = -1 if paying else 1
        usd_left = usd_cents

        for index, (year, part) in enumerate(allocation):
            part_usd = usd_left if index == len(allocation) - 1 else round_half_up(part / 100 * rate)
            usd_left -= part_usd
            event = book_event(
                db, user_id, "SETTLEMENT", sign * part, rate, year,
                source=source,
                # La contrainte UNIQUE(user_id, request_id) n'autorise qu'une ligne par id : suffixe pour les suivantes
                request_id=request_id if index == 0 else f"{request_id}#{index + 1}",
            )
            event.amount_usd_cents = sign * part_usd

            if index == 0:
                first_event = event

        result = {
            "direction": "pay" if paying else "receive",
            "amount_eur": cents_to_eur(amount_cents),
            "amount_usd": cents_to_eur(usd_cents),
            "usd_per_eur": rate,
            "cash_before_usd": cash_before,
            "cash_after_usd": cash_after,
            "outstanding_eur": cents_to_eur(outstanding + amount_cents * sign),
            "allocation": [{"year": year, "amount_eur": cents_to_eur(part)} for year, part in allocation],
        }
        first_event.details = json.dumps({"result": result})
        db.commit()
    except Exception:
        db.rollback()

        raise

    result["already_processed"] = False

    return result


def delete_user_tax_data(db: Session, user_id: int) -> None:
    """Supprime toutes les données de taxes d'un profil, dans la transaction de l'appelant.

    tax_events est append-only : le garde-fou tax_guard est levé le temps de cette transaction
    (si elle échoue, le rollback le remet à 0 avec le reste).
    """
    db.query(TaxLotDisposal).filter(TaxLotDisposal.user_id == user_id).delete(synchronize_session=False)
    db.query(TaxLot).filter(TaxLot.user_id == user_id).delete(synchronize_session=False)
    db.query(TaxYear).filter(TaxYear.user_id == user_id).delete(synchronize_session=False)

    guard = db.query(TaxGuard).filter(TaxGuard.id == 1).first()

    if guard is None:
        # Base sans la ligne de garde-fou (ne devrait pas arriver) : la créer
        guard = TaxGuard(id=1, allow_delete=0)
        db.add(guard)
        db.flush()

    guard.allow_delete = 1
    db.flush()
    db.query(TaxEvent).filter(TaxEvent.user_id == user_id).delete(synchronize_session=False)
    guard.allow_delete = 0
    db.flush()
