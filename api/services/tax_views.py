"""Champs de taxes ajoutés aux réponses existantes (portfolio, historique)."""
from sqlalchemy import func
from sqlalchemy.orm import Session

from api.db.models import TaxEvent, User
from api.services import taxes
from api.services.tax_math import cents_to_eur


def trade_tax_map(db: Session, user_id: int) -> dict:
    """{trade_id: {"tob_eur", "cgt_eur"}} pour toutes les taxes liées à un trade du profil."""
    rows = (
        db.query(TaxEvent.trade_id, TaxEvent.tax_type, func.sum(TaxEvent.amount_eur_cents))
        .filter(TaxEvent.user_id == user_id, TaxEvent.trade_id.isnot(None),
                TaxEvent.tax_type.in_(("TOB", "CGT", "CGT_ADJ")))
        .group_by(TaxEvent.trade_id, TaxEvent.tax_type)
        .all()
    )
    result = {}

    for trade_id, tax_type, cents in rows:
        entry = result.setdefault(trade_id, {"tob_eur": 0.0, "cgt_eur": 0.0})
        key = "tob_eur" if tax_type == "TOB" else "cgt_eur"
        entry[key] = round(entry[key] + cents_to_eur(int(cents)), 2)

    return result


def portfolio_tax_fields(db: Session, user: User, total_worth_usd: float, original_amount: float = 2000) -> dict:
    """tax_regime, taxes dues et valeur nette après taxes dues, pour GET /api/profiles/{id}."""
    totals = taxes.get_totals(db, user.id)
    outstanding_eur = totals["outstanding_eur"]
    rate = taxes.usd_per_eur_or_none()
    outstanding_usd = round(outstanding_eur * rate, 2) if rate else None

    if outstanding_usd is None and outstanding_eur == 0:
        outstanding_usd = 0.0

    net_worth = total_worth_usd - outstanding_usd if outstanding_usd is not None else None
    net_pct = (net_worth / original_amount) * 100 - 100 if net_worth is not None else None

    return {
        "tax_regime": user.tax_regime,
        "taxes_outstanding_eur": outstanding_eur,
        "taxes_outstanding_usd": outstanding_usd,
        "net_worth_usd": net_worth,
        "net_performance_pct": net_pct,
    }
