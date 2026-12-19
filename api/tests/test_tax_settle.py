"""Taxes belges, étape 2 : résumé, règlement (§5b), bascule du régime, concurrence."""
import threading

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.db.db import configure_sqlite_transactions
from api.db.models import Base, Asset, Trade, TaxEvent, TaxYear, User, UserAsset
from api.routes.taxes import router
from api.services import taxes


RATE = 1.10  # voir fake_fx_rate dans conftest.py


def make_user(session, name="alice", regime="BE", cash=1000.0):
    user = User(name=name, tax_regime=regime)
    session.add(user)
    session.flush()
    session.add(UserAsset(user_id=user.id, asset_id=4, quantity=cash))
    session.commit()

    return user


def cash_of(session, user_id):
    session.expire_all()

    return session.query(UserAsset).filter_by(user_id=user_id, asset_id=4).first().quantity


def book(session, user_id, cents, year=2026, tax_type="TOB", asset_id=None):
    taxes.book_event(session, user_id, tax_type, cents, RATE, year, asset_id=asset_id)
    session.commit()


def settle(session, user_id, expected, amount=None, request_id="r1", source="api"):
    user = session.get(User, user_id)

    return taxes.settle_taxes(session, user, expected, amount, source, request_id)


def http_error(fn, *args, **kwargs):
    with pytest.raises(HTTPException) as info:
        fn(*args, **kwargs)

    return info.value


@pytest.fixture
def client_tax(test_db):
    app = FastAPI()
    app.include_router(router)

    return TestClient(app)


def test_full_settle_debits_cash_and_keeps_net_worth(test_db):
    with test_db() as s:
        user = make_user(s)
        book(s, user.id, 10000)  # 100,00 EUR

        before = taxes.get_tax_summary(s, user.id)
        result = settle(s, user.id, 100.0)

        assert result["direction"] == "pay"
        assert result["amount_eur"] == 100.0
        assert result["amount_usd"] == 110.0
        assert result["cash_before_usd"] == 1000.0
        assert result["cash_after_usd"] == 890.0
        assert result["outstanding_eur"] == 0
        assert result["already_processed"] is False
        assert cash_of(s, user.id) == 890.0

        after = taxes.get_tax_summary(s, user.id)

        assert after["outstanding_eur"] == 0
        assert after["settled_eur"] == 100.0
        # valeur nette inchangée : cash - X, dette - X
        net_before = before["cash_usd"] - before["outstanding_usd"]
        net_after = after["cash_usd"] - after["outstanding_usd"]

        assert net_before == pytest.approx(net_after)


def test_partial_settle(test_db):
    with test_db() as s:
        user = make_user(s)
        book(s, user.id, 10000)

        result = settle(s, user.id, 100.0, amount=40.0)

        assert result["amount_eur"] == 40.0
        assert result["outstanding_eur"] == 60.0
        assert cash_of(s, user.id) == 1000.0 - 44.0


def test_oldest_year_first_allocation(test_db):
    with test_db() as s:
        user = make_user(s)
        book(s, user.id, 3000, year=2026)
        book(s, user.id, 5000, year=2027)
        book(s, user.id, 2000, year=2025)

        result = settle(s, user.id, 100.0, amount=60.0)

        assert result["allocation"] == [{"year": 2025, "amount_eur": 20.0}, {"year": 2026, "amount_eur": 30.0},
                                        {"year": 2027, "amount_eur": 10.0}]

        rows = s.query(TaxEvent).filter_by(tax_type="SETTLEMENT").order_by(TaxEvent.tax_year).all()

        assert [r.tax_year for r in rows] == [2025, 2026, 2027]
        assert [r.amount_eur_cents for r in rows] == [-2000, -3000, -1000]
        assert sum(r.amount_usd_cents for r in rows) == -6600

        by_year = {y["year"]: y["outstanding_eur"] for y in taxes.get_tax_summary(s, user.id)["by_year"]}

        assert by_year == {2025: 0, 2026: 0, 2027: 40.0}


def test_409_when_outstanding_changed(test_db):
    with test_db() as s:
        user = make_user(s)
        book(s, user.id, 10000)

        error = http_error(settle, s, user.id, 99.99)

        assert error.status_code == 409
        assert error.detail["outstanding_eur"] == 100.0
        assert cash_of(s, user.id) == 1000.0
        assert s.query(TaxEvent).filter_by(tax_type="SETTLEMENT").count() == 0


def test_400_cases(test_db):
    with test_db() as s:
        user = make_user(s, cash=50.0)

        assert http_error(settle, s, user.id, 0.0).status_code == 400  # rien dû

        book(s, user.id, 10000)
        error = http_error(settle, s, user.id, 100.0)

        assert error.status_code == 400
        assert error.detail == "insufficient cash: $110.00 needed, $50.00 available"
        assert http_error(settle, s, user.id, 100.0, amount=0.0).status_code == 400
        assert http_error(settle, s, user.id, 100.0, amount=-5.0).status_code == 400
        assert http_error(settle, s, user.id, 100.0, amount=100.01).status_code == 400
        assert cash_of(s, user.id) == 50.0
        assert s.query(TaxEvent).filter_by(tax_type="SETTLEMENT").count() == 0

        # un règlement partiel avec le cash disponible passe
        assert settle(s, user.id, 100.0, amount=40.0)["cash_after_usd"] == 6.0


def test_credit_case_receives_cash(test_db):
    with test_db() as s:
        user = make_user(s)
        book(s, user.id, 30000, tax_type="CGT")
        settle(s, user.id, 300.0, request_id="pay")
        book(s, user.id, -20000, tax_type="CGT_ADJ")

        assert taxes.get_totals(s, user.id)["outstanding_eur"] == -200.0

        cash = cash_of(s, user.id)
        result = settle(s, user.id, -200.0, request_id="recv")

        assert result["direction"] == "receive"
        assert result["amount_eur"] == 200.0
        assert result["amount_usd"] == 220.0
        assert result["outstanding_eur"] == 0
        assert cash_of(s, user.id) == pytest.approx(cash + 220.0)

        last = s.query(TaxEvent).filter_by(tax_type="SETTLEMENT").order_by(TaxEvent.id.desc()).first()

        assert last.amount_eur_cents == 20000
        assert last.amount_usd_cents == 22000


def test_idempotent_request_id(test_db):
    with test_db() as s:
        user = make_user(s)
        book(s, user.id, 3000, year=2025)
        book(s, user.id, 7000, year=2026)

        first = settle(s, user.id, 100.0, request_id="same")
        second = settle(s, user.id, 100.0, request_id="same")  # même attendu : un vrai retry réseau
        third = settle(s, user.id, 0.0, request_id="same")  # le client a déjà vu 0 : rejoué quand même

        assert first["already_processed"] is False
        assert second["already_processed"] is True
        assert third["already_processed"] is True
        assert {k: v for k, v in second.items() if k != "already_processed"} == \
               {k: v for k, v in first.items() if k != "already_processed"}
        assert cash_of(s, user.id) == 1000.0 - 110.0
        assert s.query(TaxEvent).filter_by(tax_type="SETTLEMENT").count() == 2  # une ligne par année, pas 4


def test_no_trade_row_and_allowed_when_toggle_off(test_db):
    with test_db() as s:
        user = make_user(s, regime=None)
        book(s, user.id, 10000)

        result = settle(s, user.id, 100.0)

        assert result["direction"] == "pay"
        assert s.query(Trade).count() == 0
        assert s.get(User, user.id).tax_regime is None


def test_atomicity_failure_midway(test_db, monkeypatch):
    with test_db() as s:
        user = make_user(s)
        book(s, user.id, 3000, year=2025)
        book(s, user.id, 7000, year=2026)
        original = taxes.book_event
        calls = {"n": 0}

        def flaky(*args, **kwargs):
            calls["n"] += 1

            if calls["n"] == 2:
                raise RuntimeError("boom")

            return original(*args, **kwargs)

        monkeypatch.setattr(taxes, "book_event", flaky)

        with pytest.raises(RuntimeError):
            settle(s, user.id, 100.0)

        monkeypatch.setattr(taxes, "book_event", original)

        assert cash_of(s, user.id) == 1000.0
        assert s.query(TaxEvent).filter_by(tax_type="SETTLEMENT").count() == 0
        assert taxes.get_totals(s, user.id)["outstanding_eur"] == 100.0

        # et le règlement fonctionne ensuite avec le même request_id
        assert settle(s, user.id, 100.0)["already_processed"] is False


def test_parallel_settles_on_file_db(tmp_path):
    file_engine = create_engine(
        f"sqlite:///{tmp_path / 'race.db'}", connect_args={"check_same_thread": False, "timeout": 10}
    )
    configure_sqlite_transactions(file_engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=file_engine)
    Base.metadata.create_all(bind=file_engine)

    with Session() as s:
        s.add(Asset(id=4, symbol="USD", name="Dollar", type="currency"))
        s.commit()
        user = make_user(s)
        book(s, user.id, 10000)
        user_id = user.id

    barrier = threading.Barrier(2)
    outcomes = []

    def worker(request_id):
        with Session() as session:
            user = session.get(User, user_id)
            barrier.wait()

            try:
                outcomes.append(("ok", taxes.settle_taxes(session, user, 100.0, None, "api", request_id)))
            except HTTPException as e:
                outcomes.append(("err", e.status_code))

    threads = [threading.Thread(target=worker, args=(rid,)) for rid in ("a", "b")]

    for t in threads:
        t.start()

    for t in threads:
        t.join()

    assert sorted(o[0] for o in outcomes) == ["err", "ok"]
    assert [o[1] for o in outcomes if o[0] == "err"][0] in (400, 409)

    with Session() as s:
        assert cash_of(s, user_id) == 890.0
        assert s.query(TaxEvent).filter_by(tax_type="SETTLEMENT").count() == 1

    file_engine.dispose()


def test_summary_invariants(test_db):
    with test_db() as s:
        user = make_user(s)
        book(s, user.id, 1273, year=2026, asset_id=60)
        book(s, user.id, 500, year=2026, asset_id=1)
        book(s, user.id, 4000, year=2026, tax_type="CGT")
        book(s, user.id, 900, year=2027, asset_id=60)
        settle(s, user.id, 66.73, amount=30.0)
        s.add(TaxYear(user_id=user.id, year=2026, cgt_gains_eur_cents=1200000, cgt_losses_eur_cents=100000,
                      exemption_base_eur_cents=1000000, compl_available_eur_cents=0, compl_cap_eur_cents=242600))
        s.commit()

        summary = taxes.get_tax_summary(s, user.id)
        non_asset = sum(e.amount_eur_cents for e in s.query(TaxEvent).filter(
            TaxEvent.tax_type != "SETTLEMENT", TaxEvent.asset_id.is_(None)))

        assert summary["booked_eur"] == pytest.approx(66.73)
        assert sum(summary["by_type"].values()) == pytest.approx(summary["booked_eur"])
        assert sum(a["booked_eur"] for a in summary["by_asset"]) + non_asset / 100 == pytest.approx(
            summary["booked_eur"])
        assert sum(y["outstanding_eur"] for y in summary["by_year"]) == pytest.approx(summary["outstanding_eur"])
        assert summary["outstanding_eur"] == pytest.approx(36.73)
        assert summary["by_asset"][0]["symbol"] == "AAPL"
        assert summary["usd_per_eur_now"] == RATE
        assert summary["outstanding_usd"] == pytest.approx(40.4, abs=0.01)
        assert summary["can_settle"] is True
        assert summary["settlements"][0]["amount_eur"] == 30.0
        assert summary["settlements"][0]["amount_usd"] == 33.0

        year = summary["years"][0]

        assert year["net_gain_eur"] == 11000.0
        assert year["exemption_total_eur"] == 10000.0
        assert year["exemption_used_eur"] == 10000.0
        assert year["exemption_remaining_eur"] == 0.0

        filtered = taxes.get_tax_summary(s, user.id, 2027)

        assert [y["year"] for y in filtered["by_year"]] == [2027]
        assert filtered["years"] == []
        assert filtered["outstanding_eur"] == summary["outstanding_eur"]


def test_can_settle_false_when_cash_short(test_db):
    with test_db() as s:
        user = make_user(s, cash=10.0)
        book(s, user.id, 10000)

        assert taxes.get_tax_summary(s, user.id)["can_settle"] is False


def test_toggle_writes_regime_change_once(test_db):
    with test_db() as s:
        user = make_user(s)
        book(s, user.id, 10000)

        assert taxes.set_tax_regime(s, user, "BE") == {"tax_regime": "BE", "changed": False}
        assert s.query(TaxEvent).filter_by(tax_type="REGIME_CHANGE").count() == 0
        assert taxes.set_tax_regime(s, user, None) == {"tax_regime": None, "changed": True}
        assert taxes.set_tax_regime(s, user, None)["changed"] is False
        assert s.query(TaxEvent).filter_by(tax_type="REGIME_CHANGE").count() == 1

        event = s.query(TaxEvent).filter_by(tax_type="REGIME_CHANGE").first()

        assert event.amount_eur_cents == 0
        assert taxes.get_totals(s, user.id)["outstanding_eur"] == 100.0  # le dû reste
        assert http_error(taxes.set_tax_regime, s, user, "FR").status_code == 400


def test_routes_end_to_end(client_tax, test_db):
    with test_db() as s:
        user = make_user(s)
        book(s, user.id, 10000, asset_id=60)
        uid = user.id

    summary = client_tax.get(f"/api/profiles/{uid}/taxes").json()

    assert summary["outstanding_eur"] == 100.0

    events = client_tax.get(f"/api/profiles/{uid}/taxes/events?asset=AAPL&type=TOB&limit=10").json()

    assert events["total"] == 1
    assert events["items"][0]["symbol"] == "AAPL"
    assert events["items"][0]["amount_eur"] == 100.0
    assert client_tax.get(f"/api/profiles/{uid}/taxes/disposals").json() == {"items": []}

    body = {"expected_outstanding_eur": 100.0, "amount_eur": None, "source": "frontend", "request_id": "x1"}
    paid = client_tax.post(f"/api/profiles/{uid}/taxes/settle", json=body)

    assert paid.status_code == 200
    assert paid.json()["already_processed"] is False
    assert client_tax.post(f"/api/profiles/{uid}/taxes/settle", json=body).json()["already_processed"] is True

    stale = client_tax.post(f"/api/profiles/{uid}/taxes/settle", json={**body, "request_id": "x2"})

    assert stale.status_code == 409  # attendu 100, réel 0
    assert stale.json()["detail"]["outstanding_eur"] == 0.0

    assert client_tax.put(f"/api/profiles/{uid}/tax", json={"tax_regime": None}).json() == \
        {"tax_regime": None, "changed": True}
    assert client_tax.put(f"/api/profiles/{uid}/tax", json={"tax_regime": "XX"}).status_code == 400
    assert client_tax.get("/api/profiles/999/taxes").status_code == 404
    assert client_tax.post(f"/api/profiles/{uid}/taxes/settle", json={"source": "x"}).status_code == 422
