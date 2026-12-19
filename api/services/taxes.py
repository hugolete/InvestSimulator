"""Taxes belges : registre des taxes dues (tax_events), TOB, totaux.

Principe (PLAN_belgian_taxes.md §1c) : une taxe n'ajoute JAMAIS que une ligne au registre ;
la trésorerie ne bouge que lors d'un règlement explicite. Tous les montants d'argent sont
des entiers en centimes. Les fonctions d'écriture n'appellent pas db.commit() : l'appelant
(buy_asset / sell_asset) commit le trade et ses lignes de taxes en une seule transaction.
"""
import json
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from api.db.models import TaxEvent, TaxGuard, TaxLot, TaxLotDisposal, TaxYear, TAX_EVENT_TYPES
from api.services import fx
from api.services.tax_math import cents_to_eur, round_half_up, tob_eur_cents
from api.services.tax_rules_be import tob_rule


TAX_REGIME_BE = "BE"

# Types d'actifs sans TOB (pas de bourse reconnue / pas de titre)
NO_TOB_TYPES = ("crypto", "currency", "fiat")


def is_taxed(user) -> bool:
    return getattr(user, "tax_regime", None) == TAX_REGIME_BE


def tob_category_for(asset) -> str:
    """Catégorie de TOB d'un actif : la colonne explicite, sinon déduite du type."""
    if asset.tob_category:
        return asset.tob_category

    return "none" if asset.type in NO_TOB_TYPES else "stock"


def get_rate_or_503() -> float:
    """Taux USD par EUR ; une panne totale du taux (aucun taux connu) refuse l'opération taxée."""
    try:
        return fx.get_usd_per_eur()
    except fx.FxRateUnavailable as e:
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

    year = (trade.timestamp or datetime.now(timezone.utc)).year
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
