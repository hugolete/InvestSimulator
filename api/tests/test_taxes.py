"""Taxes belges, étape 1 : TOB au registre, trésorerie intacte, atomicité, append-only, delete_profile."""
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from api.db.models import Asset, Trade, TaxEvent, TaxLot, User, UserAsset
from api.services import profiles, taxes
from api.services.trade import buy_asset, sell_asset


RATE = 1.10  # voir fake_fx_rate dans conftest.py


def make_user(session, name="alice", regime="BE", cash=100_000.0):
    user = User(name=name, tax_regime=regime)
    session.add(user)
    session.flush()
    session.add(UserAsset(user_id=user.id, asset_id=4, quantity=cash))
    session.commit()

    return user


def cash_of(session, user):
    return session.query(UserAsset).filter_by(user_id=user.id, asset_id=4).first().quantity


def asset(session, symbol):
    return session.query(Asset).filter_by(symbol=symbol).first()


def buy(session, user, symbol, amount, price=100.0):
    with patch("api.services.trade.get_prix", return_value=price):
        return buy_asset(user, asset(session, symbol), amount, "USD", "test", session)


def sell(session, user, symbol, qty, price=100.0):
    with patch("api.services.trade.get_prix", return_value=price):
        return sell_asset(user, asset(session, symbol), qty, "USD", "test", session)


def test_tob_booked_on_buy_and_sell(test_db):
    with test_db() as s:
        user = make_user(s)
        buy(s, user, "AAPL", 4000.0)

        events = s.query(TaxEvent).all()

        assert len(events) == 1
        assert events[0].tax_type == "TOB"
        # 4000 USD / 1.10 = 3636.36 EUR x 0.35 % = 12.73 EUR
        assert events[0].amount_eur_cents == 1273
        assert events[0].amount_usd_cents == 1400
        assert events[0].trade_id is not None
        assert s.query(Trade).first().usd_per_eur == RATE

        sell(s, user, "AAPL", 40.0)

        assert s.query(TaxEvent).count() == 2
        assert taxes.get_totals(s, user.id)["outstanding_eur"] == pytest.approx(25.46)


def test_cash_is_never_touched_by_tax(test_db):
    with test_db() as s:
        taxed = make_user(s, "taxed", "BE")
        free = make_user(s, "free", None)

        for user in (taxed, free):
            buy(s, user, "AAPL", 5000.0)
            sell(s, user, "AAPL", 20.0, price=120.0)

        assert cash_of(s, taxed) == cash_of(s, free)
        assert s.query(TaxEvent).filter_by(user_id=free.id).count() == 0
        assert s.query(TaxEvent).filter_by(user_id=taxed.id).count() == 2


def test_crypto_has_no_tob(test_db):
    with test_db() as s:
        user = make_user(s)
        buy(s, user, "BTC", 5000.0, price=50_000.0)

        assert s.query(TaxEvent).count() == 0


def test_tob_cap_applies(test_db):
    with test_db() as s:
        user = make_user(s, cash=10_000_000.0)
        buy(s, user, "AAPL", 2_000_000.0)

        event = s.query(TaxEvent).one()

        assert event.amount_eur_cents == 160_000  # plafond 1 600 EUR


def test_untaxed_profile_has_no_tax_event_but_keeps_lots(test_db):
    """Profil non taxé : aucune ligne au registre, mais le taux est lu et le lot FIFO est tenu."""
    with test_db() as s:
        user = make_user(s, regime=None)
        buy(s, user, "AAPL", 1000.0)

        assert s.query(TaxEvent).count() == 0
        assert s.query(Trade).first().usd_per_eur == RATE
        assert s.query(TaxLot).count() == 1


def test_tob_category_from_type_when_column_empty(test_db):
    with test_db() as s:
        assert taxes.tob_category_for(asset(s, "BTC")) == "none"
        assert taxes.tob_category_for(asset(s, "AAPL")) == "stock"

        explicit = asset(s, "AAPL")
        explicit.tob_category = "etf_eea"

        assert taxes.tob_category_for(explicit) == "etf_eea"


def test_fx_unavailable_refuses_taxed_trade_and_changes_nothing(test_db):
    with test_db() as s:
        user = make_user(s)

        with patch("api.services.fx.get_usd_per_eur", side_effect=taxes.fx.FxRateUnavailable("down")):
            with pytest.raises(HTTPException) as exc:
                buy(s, user, "AAPL", 1000.0)

        assert exc.value.status_code == 503
        assert s.query(Trade).count() == 0
        assert cash_of(s, user) == 100_000.0


def test_tax_failure_rolls_back_trade(test_db):
    with test_db() as s:
        user = make_user(s)

        with patch("api.services.trade.book_tob", side_effect=RuntimeError("boom")):
            with pytest.raises(RuntimeError):
                buy(s, user, "AAPL", 1000.0)

        assert s.query(Trade).count() == 0
        assert s.query(TaxEvent).count() == 0
        assert cash_of(s, user) == 100_000.0


def test_ledger_is_append_only(test_db):
    with test_db() as s:
        user = make_user(s)
        buy(s, user, "AAPL", 1000.0)

        with pytest.raises(DatabaseError):
            s.execute(text("UPDATE tax_events SET amount_eur_cents = 0"))

        s.rollback()

        with pytest.raises(DatabaseError):
            s.execute(text("DELETE FROM tax_events"))

        s.rollback()

        assert s.query(TaxEvent).count() == 1


def test_thousand_tob_rows_sum_exactly(test_db):
    with test_db() as s:
        user = make_user(s)

        for i in range(1000):
            taxes.book_event(s, user.id, "TOB", 1 + (i * 7) % 13, RATE, 2026)

        s.commit()

        expected = sum(1 + (i * 7) % 13 for i in range(1000))

        assert taxes.sum_events(s, user.id) == expected


def test_delete_profile_removes_taxes_and_reused_id_starts_clean(test_db):
    with test_db() as s:
        user = make_user(s)
        user_id = user.id
        buy(s, user, "AAPL", 4000.0)

        assert s.query(TaxEvent).filter_by(user_id=user_id).count() == 1

        profiles.delete_profile(user_id, s)

        assert s.query(TaxEvent).count() == 0
        assert s.execute(text("SELECT allow_delete FROM tax_guard")).scalar() == 0

        new_user = profiles.create_profile("bob", s)

        assert taxes.get_totals(s, new_user.id)["outstanding_eur"] == 0.0
        assert s.query(TaxLot).filter_by(user_id=new_user.id).count() == 0


def test_new_profile_is_taxed_by_default(test_db):
    with test_db() as s:
        assert profiles.create_profile("carol", s).tax_regime == "BE"


def test_buy_endpoint_exposes_tob_fields(client, test_db):
    with test_db() as s:
        make_user(s)

    with patch("api.services.trade.get_prix", return_value=100.0):
        r = client.post("/api/buy", data={"user_id": 1, "symbol": "AAPL", "amount_fiat": 4000, "comment": "t"})

    assert r.status_code == 200
    body = r.json()

    assert body["tob_eur"] == pytest.approx(12.73)
    assert body["tob_usd"] == pytest.approx(14.0)
    assert body["taxes_owed_total_eur"] == pytest.approx(12.73)

    r = client.get("/api/profiles/1/taxes")

    assert r.json()["outstanding_eur"] == pytest.approx(12.73)
    assert r.json()["by_type"] == {"TOB": pytest.approx(12.73)}


def test_taxes_summary_includes_profile_name(client, test_db):
    """Le bot affiche le nom depuis /taxes, sans recharger tout le portfolio (et tous les prix)."""
    with test_db() as s:
        make_user(s, name="alice")

    r = client.get("/api/profiles/1/taxes")

    assert r.status_code == 200
    assert r.json()["profile_name"] == "alice"


def test_get_asset_does_not_run_order_triggers(client, test_db):
    """GET /api/assets/{symbol} est une lecture : le watcher seul exécute les ordres."""
    with patch("api.main.check_triggers") as triggers, \
         patch("api.main.get_prix", return_value=123.0):
        r = client.get("/api/assets/BTC")

    assert r.status_code == 200
    assert r.json()["price"] == 123.0
    triggers.assert_not_called()
