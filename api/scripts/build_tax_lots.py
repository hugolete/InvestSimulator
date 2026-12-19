"""Rattrapage des lots FIFO (PLAN_belgian_taxes.md §4d) : python -m api.scripts.build_tax_lots [--user N] [--dry-run]

Rejoue tous les trades de chaque profil dans l'ordre chronologique :
- taux EUR/USD historique à la date de chaque trade (écrit dans trades.usd_per_eur s'il manque) ;
- un lot par achat, avec step-up pour les achats d'avant le 1er janvier 2026 (dernière clôture de 2025) ;
- les ventes consomment les lots en FIFO ; les cessions sont écrites avec taxed = False
  (rien n'est inscrit rétroactivement, décision 4) ;
- la ligne tax_years 2026 est créée à titre de rapport (compteurs à zéro, cgt_booked = 0).

Idempotent : un achat qui a déjà son lot et une vente qui a déjà ses cessions sont ignorés.
--dry-run exécute tout puis annule la transaction (rien n'est écrit) et affiche ce qu'on aurait payé en 2026.

Source du step-up (à relire) : clôture journalière non ajustée de yfinance (auto_adjust=False, sinon les
dividendes déplaceraient le prix) du dernier jour de bourse <= 31/12/2025 ; pour le crypto, le ticker
Yahoo "<SYMBOLE>-USD" (clôture à minuit UTC). La fonction est injectable (`price_func`) pour les tests.
"""
import argparse
import sys
from datetime import date, timedelta

from sqlalchemy.orm import Session

from api.db.models import Asset, TaxLot, TaxLotDisposal, Trade, User
from api.services import fx
from api.services.tax_lots import (
    MissingTaxLotError, get_or_create_tax_year, has_lots, lot_holding_gaps, record_buy, record_sell,
    recompute_tax_year,
)
from api.services.tax_math import round_half_up, tob_eur_cents
from api.services.tax_rules_be import CGT_START, STEP_UP_DATE, cgt_rules_for
from api.services.taxes import tax_date_of, tax_year_of, tob_category_for


def strict_historical_rate(at):
    """Taux historique exact, sinon FxRateUnavailable : jamais le taux du jour à la place (il serait
    écrit pour toujours dans trades.usd_per_eur et dans le coût des lots)."""
    return fx.get_usd_per_eur(at=at, strict=True)


def default_price_func(asset) -> float | None:
    """Dernière clôture non ajustée (USD) <= 31/12/2025 via yfinance ; None si indisponible."""
    import yfinance as yf

    symbol = f"{asset.symbol}-USD" if asset.type == "crypto" else asset.symbol

    try:
        df = yf.Ticker(symbol).history(
            start=(STEP_UP_DATE - timedelta(days=10)).isoformat(),
            end=(STEP_UP_DATE + timedelta(days=1)).isoformat(),
            interval="1d",
            auto_adjust=False,
        )
        closes = df["Close"].dropna()

        return float(closes.iloc[-1]) if not closes.empty else None
    except Exception:
        return None


def _would_have_paid(db: Session, user_id: int, year: int) -> dict:
    """Ce qu'on aurait payé sur `year` : TOB de tous les trades de l'année + impôt sur toutes les cessions."""
    tob_cents = 0
    trades = (
        db.query(Trade, Asset).join(Asset, Asset.id == Trade.asset_id)
        .filter(Trade.user_id == user_id).all()
    )

    for trade, asset in trades:
        if tax_year_of(trade.timestamp) != year or not has_lots(asset) or trade.usd_per_eur is None:
            continue

        category = tob_category_for(asset)

        if category == "none":
            continue

        tob_cents += tob_eur_cents(trade.quantity * trade.price, category, trade.usd_per_eur)[0]

    gains = 0
    losses = 0

    for disposal in db.query(TaxLotDisposal).filter(TaxLotDisposal.user_id == user_id, TaxLotDisposal.tax_year == year):
        if disposal.gain_eur_cents > 0:
            gains += disposal.gain_eur_cents
        else:
            losses += -disposal.gain_eur_cents

    rules = cgt_rules_for(year)
    excess = max(0, gains - losses - round(rules["exemption_eur"] * 100))

    return {
        "tob_eur_cents": tob_cents,
        "gains_eur_cents": gains,
        "losses_eur_cents": losses,
        "cgt_due_eur_cents": round_half_up(rules["rate"] * excess / 100),
    }


def _replay_user(db: Session, user: User, fx_func, price_func, price_cache: dict, report: dict) -> dict:
    """Rejoue les trades d'un profil ; renvoie ses compteurs."""
    stats = {"lots_created": 0, "disposals_created": 0, "rates_filled": 0}
    trades = db.query(Trade).filter(Trade.user_id == user.id).order_by(Trade.timestamp, Trade.id).all()
    assets = {a.id: a for a in db.query(Asset).all()}
    lot_trade_ids = {row[0] for row in db.query(TaxLot.buy_trade_id).filter(TaxLot.user_id == user.id)}
    sold_trade_ids = {row[0] for row in db.query(TaxLotDisposal.sell_trade_id).filter(TaxLotDisposal.user_id == user.id)}

    for trade in trades:
        asset = assets.get(trade.asset_id)

        if asset is None or not has_lots(asset):
            continue

        trade_day = tax_date_of(trade.timestamp)

        if trade.usd_per_eur is None:
            trade.usd_per_eur = fx_func(at=trade_day)
            stats["rates_filled"] += 1

        rate = trade.usd_per_eur

        if trade.side == "BUY" and trade.id not in lot_trade_ids:
            step_up = None

            if trade_day < CGT_START:
                step_up = _step_up_unit_eur(asset, fx_func, price_func, price_cache, report)

            record_buy(db, user, asset, trade, rate, step_up_unit_eur=step_up)
            stats["lots_created"] += 1
        elif trade.side == "SELL" and trade.id not in sold_trade_ids:
            # strict : un historique incomplet est signalé (profil en erreur) au lieu d'être ignoré
            disposals = record_sell(db, user, asset, trade, rate, taxed=False, strict=True)
            stats["disposals_created"] += len(disposals)

    return stats


def _step_up_unit_eur(asset, fx_func, price_func, price_cache: dict, report: dict) -> float | None:
    """Valeur unitaire en EUR au 31/12/2025 ; None (avec avertissement) si le prix est introuvable."""
    if asset.id not in price_cache:
        price_cache[asset.id] = price_func(asset)

    price = price_cache[asset.id]

    if price is None:
        warning = f"{asset.symbol}: clôture 2025 introuvable, coût d'achat réel utilisé sans step-up"

        if warning not in report["warnings"]:
            report["warnings"].append(warning)

        return None

    return price / fx_func(at=STEP_UP_DATE)


def build_tax_lots(db: Session, user_id: int | None = None, dry_run: bool = False,
                   fx_func=None, price_func=None, backup_func=None) -> dict:
    """Rejoue l'historique. Commit à la fin (sauf --dry-run : rollback). Renvoie le rapport.

    `fx_func(at=date)` et `price_func(asset)` sont injectables ; `backup_func` est appelé avant
    toute écriture (hors dry-run) : le script en ligne de commande lui passe api.db.backup.backup_db.
    """
    fx_func = fx_func or strict_historical_rate
    price_func = price_func or default_price_func
    report = {"dry_run": dry_run, "users": {}, "warnings": [], "errors": [], "gaps": [], "backup": None}

    if not dry_run and backup_func is not None:
        report["backup"] = str(backup_func())

    query = db.query(User).order_by(User.id)

    if user_id is not None:
        query = query.filter(User.id == user_id)

    price_cache = {}

    for user in query.all():
        savepoint = db.begin_nested()

        try:
            stats = _replay_user(db, user, fx_func, price_func, price_cache, report)
            db.flush()
            get_or_create_tax_year(db, user.id, CGT_START.year)
            recompute_tax_year(db, user.id, CGT_START.year)
            stats["would_have_paid_2026"] = _would_have_paid(db, user.id, CGT_START.year)
            savepoint.commit()
            report["users"][user.id] = stats
        except (MissingTaxLotError, fx.FxRateUnavailable) as exc:
            savepoint.rollback()
            report["errors"].append(f"profil {user.id} ({user.name}) : {exc}")

    # Rapprochement lots / avoirs : des lots qui couvrent moins que l'avoir bloqueraient une vente taxée
    db.flush()

    for gap in lot_holding_gaps(db, user_id):
        report["gaps"].append(gap)
        line = (
            f"profil {gap['user_id']} {gap['symbol']} : lots {gap['lots_qty']:.10g}, "
            f"détenu {gap['held_qty']:.10g} (écart {gap['gap']:+.10g})"
        )

        if gap["gap"] < 0:
            report["errors"].append(f"{line} : lots insuffisants, une vente taxée serait refusée")
        else:
            report["warnings"].append(f"{line} : lots en trop (sans effet sur les ventes)")

    if dry_run:
        db.rollback()
    else:
        db.commit()

    return report


def format_report(report: dict) -> str:
    lines = ["=== Rapport build_tax_lots" + (" (DRY-RUN : rien n'est écrit)" if report["dry_run"] else "") + " ==="]

    for uid, stats in report["users"].items():
        paid = stats["would_have_paid_2026"]
        lines.append(
            f"profil {uid}: {stats['lots_created']} lots, {stats['disposals_created']} cessions, "
            f"{stats['rates_filled']} taux ajoutés. En 2026 on aurait payé : "
            f"TOB {paid['tob_eur_cents'] / 100:.2f} EUR + plus-values {paid['cgt_due_eur_cents'] / 100:.2f} EUR "
            f"(gains {paid['gains_eur_cents'] / 100:.2f}, pertes {paid['losses_eur_cents'] / 100:.2f})"
        )

    lines.extend(f"AVERTISSEMENT {w}" for w in report["warnings"])
    lines.extend(f"ERREUR {e}" for e in report["errors"])

    if report["backup"]:
        lines.append(f"Sauvegarde : {report['backup']}")

    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Reconstruit les lots FIFO depuis l'historique des trades")
    parser.add_argument("--user", type=int, default=None, help="un seul profil (id)")
    parser.add_argument("--dry-run", action="store_true", help="n'écrit rien, affiche le rapport")
    args = parser.parse_args(argv)

    from api.db.backup import backup_db
    from api.db.db import SessionLocal

    with SessionLocal() as db:
        report = build_tax_lots(db, user_id=args.user, dry_run=args.dry_run, backup_func=backup_db)

    print(format_report(report))

    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
