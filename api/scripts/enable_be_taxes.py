"""Mise en service des taxes belges (PLAN_belgian_taxes.md §8) : python -m api.scripts.enable_be_taxes [--user N] [--dry-run]

Passe tax_regime = "BE" sur les profils qui n'en ont pas et écrit un événement REGIME_CHANGE par profil.
Un profil qui a déjà un REGIME_CHANGE (régime choisi à la main, ex. décoché à la création ou désactivé
plus tard) est laissé tel quel : relancer le script ne réactive jamais un profil coupé volontairement.
Refuse de tourner si un profil a des achats sans lot, ou des lots qui couvrent moins que ce qu'il détient :
lancer d'abord api.scripts.build_tax_lots.
"""
import argparse
import sys

from sqlalchemy.orm import Session

from api.db.models import Asset, TaxEvent, TaxLot, Trade, User
from api.services.tax_lots import has_lots, lot_holding_gaps
from api.services.taxes import TAX_REGIME_BE, book_event, tax_year_of, usd_per_eur_or_none


class BackfillMissingError(RuntimeError):
    """Des profils ont des trades sans lots : le rattrapage n'a pas été fait."""


def profiles_missing_lots(db: Session, user_id: int | None = None) -> list[int]:
    """Profils ayant au moins un achat (hors monnaies) sans lot FIFO, ou moins de lots que d'avoir."""
    lot_trade_ids = {row[0] for row in db.query(TaxLot.buy_trade_id)}
    assets = {a.id: a for a in db.query(Asset).all()}
    missing = set()
    buys = db.query(Trade).filter(Trade.side == "BUY")

    if user_id is not None:
        buys = buys.filter(Trade.user_id == user_id)

    for trade in buys:
        asset = assets.get(trade.asset_id)

        if asset is not None and has_lots(asset) and trade.id not in lot_trade_ids:
            missing.add(trade.user_id)

    for gap in lot_holding_gaps(db, user_id):
        if gap["gap"] < 0:
            missing.add(gap["user_id"])

    return sorted(missing)


def enable_be_taxes(db: Session, dry_run: bool = False, user_id: int | None = None) -> list[int]:
    """Active le régime BE ; renvoie les ids des profils concernés. Sans --dry-run, commit."""
    missing = profiles_missing_lots(db, user_id)

    if missing:
        raise BackfillMissingError(
            f"Profils avec des achats sans lot ou des lots insuffisants : {missing}. "
            "Lancer d'abord python -m api.scripts.build_tax_lots (et lire son rapport)"
        )

    already_chosen = {row[0] for row in db.query(TaxEvent.user_id).filter(TaxEvent.tax_type == "REGIME_CHANGE")}
    query = db.query(User).filter(User.tax_regime.is_(None)).order_by(User.id)

    if user_id is not None:
        query = query.filter(User.id == user_id)

    users = [user for user in query.all() if user.id not in already_chosen]

    if not users:
        return []

    # Événement à 0 € : le taux n'est qu'informatif, une panne de Frankfurter ne bloque pas la mise en service
    rate = usd_per_eur_or_none()
    year = tax_year_of()

    for user in users:
        user.tax_regime = TAX_REGIME_BE
        event = book_event(
            db, user.id, "REGIME_CHANGE", 0, rate or 1.0, year,
            details={"from": None, "to": TAX_REGIME_BE, "source": "enable_be_taxes"},
        )
        event.usd_per_eur = rate

    if dry_run:
        db.rollback()
    else:
        db.commit()

    return [user.id for user in users]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Active les taxes belges sur les profils non taxés")
    parser.add_argument("--user", type=int, default=None, help="un seul profil (id)")
    parser.add_argument("--dry-run", action="store_true", help="n'écrit rien")
    args = parser.parse_args(argv)

    from api.db.db import SessionLocal

    with SessionLocal() as db:
        try:
            ids = enable_be_taxes(db, dry_run=args.dry_run, user_id=args.user)
        except BackfillMissingError as exc:
            print(f"REFUSÉ : {exc}")

            return 1

    prefix = "(dry-run) " if args.dry_run else ""
    print(f"{prefix}Taxes belges activées sur {len(ids)} profil(s) : {ids}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
