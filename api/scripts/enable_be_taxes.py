"""Mise en service des taxes belges (PLAN_belgian_taxes.md §8) : python -m api.scripts.enable_be_taxes [--dry-run]

Passe tax_regime = "BE" sur tous les profils qui n'en ont pas et écrit un événement REGIME_CHANGE par profil.
Refuse de tourner si un profil a des achats sans lot : lancer d'abord api.scripts.build_tax_lots.
"""
import argparse
import sys
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from api.db.models import Asset, TaxLot, Trade, User
from api.services import fx
from api.services.tax_lots import has_lots
from api.services.taxes import TAX_REGIME_BE, book_event


class BackfillMissingError(RuntimeError):
    """Des profils ont des trades sans lots : le rattrapage n'a pas été fait."""


def profiles_missing_lots(db: Session) -> list[int]:
    """Profils ayant au moins un achat (hors monnaies) sans lot FIFO."""
    lot_trade_ids = {row[0] for row in db.query(TaxLot.buy_trade_id)}
    assets = {a.id: a for a in db.query(Asset).all()}
    missing = set()

    for trade in db.query(Trade).filter(Trade.side == "BUY"):
        asset = assets.get(trade.asset_id)

        if asset is not None and has_lots(asset) and trade.id not in lot_trade_ids:
            missing.add(trade.user_id)

    return sorted(missing)


def enable_be_taxes(db: Session, dry_run: bool = False) -> list[int]:
    """Active le régime BE ; renvoie les ids des profils concernés. Sans --dry-run, commit."""
    missing = profiles_missing_lots(db)

    if missing:
        raise BackfillMissingError(
            f"Profils avec des achats sans lot : {missing}. Lancer d'abord python -m api.scripts.build_tax_lots"
        )

    users = db.query(User).filter(User.tax_regime.is_(None)).order_by(User.id).all()

    if not users:
        return []

    usd_per_eur = fx.get_usd_per_eur()
    year = datetime.now(timezone.utc).year

    for user in users:
        user.tax_regime = TAX_REGIME_BE
        book_event(
            db, user.id, "REGIME_CHANGE", 0, usd_per_eur, year,
            details={"from": None, "to": TAX_REGIME_BE, "source": "enable_be_taxes"},
        )

    if dry_run:
        db.rollback()
    else:
        db.commit()

    return [user.id for user in users]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Active les taxes belges sur tous les profils non taxés")
    parser.add_argument("--dry-run", action="store_true", help="n'écrit rien")
    args = parser.parse_args(argv)

    from api.db.db import SessionLocal

    with SessionLocal() as db:
        try:
            ids = enable_be_taxes(db, dry_run=args.dry_run)
        except BackfillMissingError as exc:
            print(f"REFUSÉ : {exc}")

            return 1

    prefix = "(dry-run) " if args.dry_run else ""
    print(f"{prefix}Taxes belges activées sur {len(ids)} profil(s) : {ids}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
