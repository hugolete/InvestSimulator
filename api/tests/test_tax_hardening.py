"""Corrections de la revue des commits taxes : verrous SQLite, repli du taux, lots, fuseau, EUR, arrondis."""
import math
import threading
import time
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from api.db.db import begin_immediate, configure_sqlite_transactions
from api.db.models import Asset, TaxEvent, TaxLot, TaxLotDisposal, Trade, User, UserAsset
from api.scripts.build_tax_lots import build_tax_lots
from api.scripts.enable_be_taxes import BackfillMissingError, enable_be_taxes
from api.services import fx
from api.services.tax_lots import (
    MissingTaxLotError, lot_holding_gaps, quantity_tolerance, record_buy, record_sell,
)
from api.services.taxes import (
    _iso, book_event, get_rate_or_503, get_tax_summary, set_tax_regime, settle_taxes, tax_date_of, tax_year_of,
)
from api.services.trade import buy_asset, sell_asset
from api.tests.test_tax_lots import asset, buy, fake_trade, make_user, sell


def fx_down(monkeypatch):
    def raising(at=None, strict=False):
        raise fx.FxRateUnavailable("Frankfurter injoignable")

    monkeypatch.setattr(fx, "get_usd_per_eur", raising)


# ---------------------------------------------------------------------------
# 1. Transactions concurrentes
# ---------------------------------------------------------------------------

def test_concurrent_read_then_write_transactions_wait_instead_of_failing(tmp_path):
    """Avec begin_immediate, le second écrivain attend le premier au lieu de "database is locked"."""
    engine = create_engine(f"sqlite:///{tmp_path / 'lock.db'}", connect_args={"check_same_thread": False, "timeout": 10})
    configure_sqlite_transactions(engine)
    Session = sessionmaker(bind=engine, autoflush=False)

    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE t (id INTEGER PRIMARY KEY, v INTEGER)")
        conn.exec_driver_sql("INSERT INTO t VALUES (1, 0)")

    results = {}

    def worker(name, delay_before_write, hold):
        db = Session()

        try:
            begin_immediate(db)
            db.execute(text("SELECT v FROM t")).all()
            time.sleep(delay_before_write)
            db.execute(text("UPDATE t SET v = v + 1"))
            time.sleep(hold)
            db.commit()
            results[name] = "ok"
        except Exception as exc:
            db.rollback()
            results[name] = str(exc)
        finally:
            db.close()

    a = threading.Thread(target=worker, args=("A", 0.0, 0.5))
    b = threading.Thread(target=worker, args=("B", 0.2, 0.0))
    a.start()
    time.sleep(0.05)
    b.start()
    a.join()
    b.join()

    with engine.connect() as conn:
        value = conn.exec_driver_sql("SELECT v FROM t").scalar()

    engine.dispose()

    assert results == {"A": "ok", "B": "ok"}
    assert value == 2


# ---------------------------------------------------------------------------
# 2. Repli sur le dernier taux enregistré
# ---------------------------------------------------------------------------

def test_rate_falls_back_to_last_stored_trade_rate(test_db, monkeypatch):
    fx_down(monkeypatch)

    with test_db() as s:
        user = make_user(s)

        with pytest.raises(HTTPException) as exc:
            get_rate_or_503(s)

        assert exc.value.status_code == 503

        s.add(Trade(user_id=user.id, asset_id=60, side="BUY", quantity=1.0, price=1.0, usd_per_eur=1.07))
        s.commit()

        assert get_rate_or_503(s) == 1.07
        # sans session : pas de repli possible
        with pytest.raises(HTTPException):
            get_rate_or_503()


def test_trade_goes_through_with_stored_rate_when_fx_is_down(test_db, monkeypatch):
    with test_db() as s:
        user = make_user(s)
        buy(s, user, 1000.0)
        fx_down(monkeypatch)
        sell(s, user, 5.0, price=120.0)

        last = s.query(Trade).order_by(Trade.id.desc()).first()

        assert last.side == "SELL"
        assert last.usd_per_eur == 1.10  # taux du premier trade, relu en base


# ---------------------------------------------------------------------------
# 3. Lots : profils non taxés jamais bloqués, tolérance relative, rapprochement
# ---------------------------------------------------------------------------

def test_untaxed_sell_without_lot_is_accepted(test_db):
    with test_db() as s:
        user = make_user(s, regime=None)
        s.add(UserAsset(user_id=user.id, asset_id=60, quantity=5.0))
        s.commit()

        sell(s, user, 5.0)

        assert s.query(Trade).filter_by(side="SELL").count() == 1
        assert s.query(TaxLotDisposal).count() == 0


def test_taxed_sell_without_lot_is_still_refused(test_db):
    with test_db() as s:
        user = make_user(s)
        s.add(UserAsset(user_id=user.id, asset_id=60, quantity=5.0))
        s.commit()

        with pytest.raises(MissingTaxLotError):
            sell(s, user, 5.0)


def test_tolerance_is_relative_for_large_quantities(test_db):
    assert quantity_tolerance(1.0) == 1e-8
    assert quantity_tolerance(1e9) == pytest.approx(1e-3)

    with test_db() as s:
        user = make_user(s)
        ts = datetime(2026, 3, 1, 12, tzinfo=timezone.utc)
        qty = 3e8
        buy_trade = fake_trade(s, user, "BUY", qty, 1e-5, ts)
        record_buy(s, user, asset(s), buy_trade, 1.0)
        # écart de flottant (1e-7) au-dessus de 1e-8 absolu, mais négligeable pour 3e8 unités
        sell_trade = fake_trade(s, user, "SELL", qty + 1e-7, 1e-5, ts)
        record_sell(s, user, asset(s), sell_trade, 1.0)

        assert s.query(TaxLot).one().qty_remaining == 0.0


def test_lot_holding_gaps_and_refusals(test_db):
    with test_db() as s:
        user = make_user(s, regime=None)
        buy(s, user, 300.0)  # 3 AAPL, lot de 3
        s.query(UserAsset).filter_by(user_id=user.id, asset_id=60).one().quantity = 5.0  # avoir hors trades
        s.commit()

        gaps = lot_holding_gaps(s)

        assert [(g["symbol"], g["gap"]) for g in gaps] == [("AAPL", pytest.approx(-2.0))]

        report = build_tax_lots(s, fx_func=lambda at: 1.1, price_func=lambda a: 100.0)

        assert any("lots insuffisants" in e for e in report["errors"])

        with pytest.raises(BackfillMissingError):
            enable_be_taxes(s)


# ---------------------------------------------------------------------------
# 6. Règlement : le rejeu idempotent passe même sans taux
# ---------------------------------------------------------------------------

def test_settle_replay_works_without_rate_and_new_settle_gets_503(test_db, monkeypatch):
    with test_db() as s:
        user = make_user(s)
        book_event(s, user.id, "TOB", 500, 1.1, 2026)
        s.commit()

        first = settle_taxes(s, user, 5.0, None, "api", "req-1")

        assert first["already_processed"] is False

        book_event(s, user.id, "TOB", 300, 1.1, 2026)
        s.commit()
        fx_down(monkeypatch)

        assert settle_taxes(s, user, 3.0, None, "api", "req-1")["already_processed"] is True

        with pytest.raises(HTTPException) as exc:
            settle_taxes(s, user, 3.0, None, "api", "req-2")

        assert exc.value.status_code == 503


# ---------------------------------------------------------------------------
# 9. Année fiscale à l'heure de Bruxelles
# ---------------------------------------------------------------------------

def test_tax_year_follows_brussels_time():
    assert tax_year_of(datetime(2026, 12, 31, 23, 30)) == 2027  # naïf = UTC ; 00:30 le 1er janvier à Bruxelles
    assert tax_year_of(datetime(2026, 12, 31, 22, 30, tzinfo=timezone.utc)) == 2026  # 23:30 à Bruxelles
    assert tax_date_of(datetime(2026, 6, 30, 22, 30)).isoformat() == "2026-07-01"  # heure d'été (UTC+2)


def test_new_year_night_sell_is_booked_in_the_new_year(test_db):
    with test_db() as s:
        user = make_user(s)
        buy_trade = fake_trade(s, user, "BUY", 1.0, 100.0, datetime(2026, 3, 1, 12))
        record_buy(s, user, asset(s), buy_trade, 1.0)
        sell_trade = fake_trade(s, user, "SELL", 1.0, 150.0, datetime(2026, 12, 31, 23, 30))
        record_sell(s, user, asset(s), sell_trade, 1.0)

        assert s.query(TaxLotDisposal).one().tax_year == 2027


# ---------------------------------------------------------------------------
# 10. enable_be_taxes : --user, choix manuels respectés, pas bloqué par le taux
# ---------------------------------------------------------------------------

def test_enable_be_taxes_respects_manual_choice_and_single_user(test_db, monkeypatch):
    with test_db() as s:
        opted_out = make_user(s, "out", "BE")
        set_tax_regime(s, opted_out, None)  # coupé volontairement : REGIME_CHANGE écrit
        a = make_user(s, "a", None)
        b = make_user(s, "b", None)
        fx_down(monkeypatch)

        assert enable_be_taxes(s, user_id=a.id) == [a.id]
        assert enable_be_taxes(s) == [b.id]
        assert s.get(User, opted_out.id).tax_regime is None

        event = s.query(TaxEvent).filter_by(user_id=b.id, tax_type="REGIME_CHANGE").one()

        assert event.usd_per_eur is None


# ---------------------------------------------------------------------------
# 11. Dates avec fuseau
# ---------------------------------------------------------------------------

def test_iso_dates_carry_utc_offset():
    assert _iso(datetime(2026, 12, 19, 15, 0)) == "2026-12-19T15:00:00+00:00"
    assert _iso(None) is None


# ---------------------------------------------------------------------------
# 14. Trades en EUR convertis en USD
# ---------------------------------------------------------------------------

def add_eur(session, user, quantity):
    session.add(Asset(id=11, symbol="EUR", name="Euro", type="currency", sector=None))
    session.add(UserAsset(user_id=user.id, asset_id=11, quantity=quantity))
    session.commit()


def test_buy_and_sell_in_eur_are_converted(test_db, monkeypatch):
    from unittest.mock import patch

    with test_db() as s:
        user = make_user(s)
        add_eur(s, user, 1000.0)

        with patch("api.services.trade.get_prix", return_value=100.0):
            qty, _ = buy_asset(user, asset(s), 100.0, "EUR", "test", s)

        assert qty == pytest.approx(1.1)  # 100 EUR = 110 USD = 1,1 AAPL à 100 USD
        assert s.query(UserAsset).filter_by(user_id=user.id, asset_id=11).one().quantity == pytest.approx(900.0)

        tob = s.query(TaxEvent).filter_by(tax_type="TOB").one()

        assert tob.base_usd == pytest.approx(110.0)
        assert tob.amount_eur_cents == 35  # 0,35 % de 100 EUR

        with patch("api.services.trade.get_prix", return_value=100.0):
            credited, _ = sell_asset(user, asset(s), 1.1, "EUR", "test", s)

        assert credited == pytest.approx(100.0)  # 110 USD = 100 EUR


def test_unsupported_trade_currency_is_refused(test_db):
    from unittest.mock import patch

    with test_db() as s:
        user = make_user(s)
        s.add(UserAsset(user_id=user.id, asset_id=1, quantity=1.0))
        s.commit()

        with patch("api.services.trade.get_prix", return_value=100.0), pytest.raises(HTTPException) as exc:
            buy_asset(user, asset(s), 0.5, "BTC", "test", s)

        assert exc.value.status_code == 400


# ---------------------------------------------------------------------------
# Bouton "Max" : Math.floor(solde * 1e8) / 1e8 peut dépasser le solde de ~1e-11
# ---------------------------------------------------------------------------

def test_buy_max_slightly_above_balance_spends_exactly_the_balance(test_db):
    from api.tests.test_tax_lots import cash_of

    balance = 374726.43112829997
    sent = math.floor(balance * 1e8) / 1e8  # ce qu'envoie handleSetMax

    assert sent > balance  # le cas réel à couvrir

    with test_db() as s:
        user = make_user(s, cash=balance)
        qty, _ = buy(s, user, sent, price=1.0)

        assert cash_of(s, user) == 0.0
        assert qty == pytest.approx(balance)
        assert s.query(TaxLot).filter_by(user_id=user.id).one().qty_initial == balance


def test_buy_above_balance_beyond_tolerance_is_refused(test_db):
    from api.tests.test_tax_lots import cash_of

    with test_db() as s:
        user = make_user(s, cash=100.0)

        with pytest.raises(HTTPException) as exc:
            buy(s, user, 100.0 + 1e-6)

        assert exc.value.status_code == 400
        assert cash_of(s, user) == 100.0


# ---------------------------------------------------------------------------
# 15. can_settle au même arrondi que le règlement ; paramètre ?type=
# ---------------------------------------------------------------------------

def test_can_settle_uses_the_settle_rounding(test_db, monkeypatch):
    # 0,25 EUR x 0,5 = 0,125 USD : round() donnerait 0,12 (arrondi bancaire), le règlement demande 0,13
    monkeypatch.setattr(fx, "get_usd_per_eur", lambda at=None, strict=False: 0.5)

    with test_db() as s:
        user = make_user(s, cash=0.12)
        book_event(s, user.id, "TOB", 25, 0.5, 2026)
        s.commit()

        summary = get_tax_summary(s, user.id)

        assert summary["outstanding_usd"] == 0.13
        assert summary["can_settle"] is False

        s.query(UserAsset).filter_by(user_id=user.id, asset_id=4).one().quantity = 0.13
        s.commit()

        assert get_tax_summary(s, user.id)["can_settle"] is True
        assert settle_taxes(s, user, 0.25, None, "api", "r")["amount_usd"] == 0.13


def test_events_route_still_accepts_type_query_param(client, test_db):
    with test_db() as s:
        user = make_user(s)
        book_event(s, user.id, "TOB", 100, 1.1, 2026)
        book_event(s, user.id, "CGT", 200, 1.1, 2026)
        s.commit()
        user_id = user.id

    response = client.get(f"/api/profiles/{user_id}/taxes/events", params={"type": "CGT"})

    assert response.status_code == 200
    assert [item["tax_type"] for item in response.json()["items"]] == ["CGT"]


# ---------------------------------------------------------------------------
# Prix récupéré avant le verrou d'écriture (un téléchargement Yahoo ne doit pas bloquer les autres écrivains)
# ---------------------------------------------------------------------------

def _record_lock_and_price_order(monkeypatch):
    """Remplace begin_immediate et get_prix de trade.py par des versions qui notent leur ordre d'appel."""
    from api.services import trade

    calls = []
    real_begin_immediate = trade.begin_immediate

    def recording_begin_immediate(db):
        calls.append("lock")
        real_begin_immediate(db)

    def recording_get_prix(asset_id, strict=False):
        # un trade doit demander le prix strict (pas le cache ~30 min d'un marché fermé)
        calls.append("price" if strict else "price (non strict)")
        return 100.0

    monkeypatch.setattr(trade, "begin_immediate", recording_begin_immediate)
    monkeypatch.setattr(trade, "get_prix", recording_get_prix)

    return calls


def test_buy_and_sell_fetch_the_price_before_taking_the_write_lock(test_db, monkeypatch):
    with test_db() as s:
        user = make_user(s)
        calls = _record_lock_and_price_order(monkeypatch)

        buy_asset(user, asset(s), 500.0, "USD", "test", s)
        assert calls == ["price", "lock"]

        calls.clear()
        sell_asset(user, asset(s), 1.0, "USD", "test", s)
        assert calls == ["price", "lock"]


def test_missing_price_is_refused_without_taking_the_write_lock(test_db, monkeypatch):
    from api.services import trade

    with test_db() as s:
        user = make_user(s)
        calls = _record_lock_and_price_order(monkeypatch)
        # prix indisponible -> None
        monkeypatch.setattr(trade, "get_prix", lambda asset_id, strict=False: calls.append("price" if strict else "price (non strict)"))

        with pytest.raises(HTTPException) as exc:
            buy_asset(user, asset(s), 500.0, "USD", "test", s)

        assert exc.value.status_code == 404
        assert calls == ["price"]


def test_unknown_asset_is_refused_before_any_price_fetch(test_db, monkeypatch):
    with test_db() as s:
        user = make_user(s)
        calls = _record_lock_and_price_order(monkeypatch)

        with pytest.raises(HTTPException) as exc:
            buy_asset(user, None, 500.0, "USD", "test", s)

        assert exc.value.status_code == 400
        assert calls == []
