"""Endpoints et services qui chargeaient les lignes liées une par une : nombre de requêtes et comportement."""
from contextlib import contextmanager
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import event

from api.db.db import engine
from api.db.models import Asset, Order, Trade, User, UserAsset, UserPosition
from api.services.orders import check_triggers


@contextmanager
def count_selects():
    statements = []

    def record(conn, cursor, statement, *args):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


@pytest.fixture
def seeded(test_db):
    """Profil 1 avec 4 trades (BTC / AAPL), 2 positions et 2 ordres."""
    start = datetime(2025, 1, 1, 12, 0)

    with test_db() as s:
        s.add(User(id=1, name="alice", tax_regime="BE"))
        s.add(User(id=2, name="bob", tax_regime="BE"))
        s.add(UserAsset(user_id=1, asset_id=4, quantity=1000.0))

        for i, (asset_id, side) in enumerate([(1, "BUY"), (60, "BUY"), (1, "SELL"), (60, "SELL")]):
            s.add(Trade(user_id=1, asset_id=asset_id, side=side, quantity=1.0 + i, price=100.0 + i,
                        timestamp=start + timedelta(hours=i), comment=f"t{i}"))

        s.add(Trade(user_id=2, asset_id=1, side="BUY", quantity=9.0, price=1.0, timestamp=start, comment="bob"))
        s.add(UserPosition(user_id=1, asset_id=1, quantity=0.5, pmp=50000.0, total_cost=25000.0))
        s.add(UserPosition(user_id=1, asset_id=60, quantity=2.0, pmp=100.0, total_cost=200.0))
        s.add(Order(user_id=1, asset_id=1, order_type="STOP_LOSS", target_percentage=-5.0, trigger_price=50000.0, quantity=0.5))
        s.add(Order(user_id=1, asset_id=60, order_type="TAKE_PROFIT", target_percentage=10.0, trigger_price=110.0, quantity=1.0))
        s.commit()

    return test_db


class TestTradeHistory:
    def test_default_returns_every_trade_oldest_first(self, client, seeded):
        data = client.get("/api/profiles/1/history").json()

        assert [t["comment"] for t in data] == ["t0", "t1", "t2", "t3"]  # ordre historique, sans le trade de bob
        assert [t["symbol"] for t in data] == ["BTC", "AAPL", "BTC", "AAPL"]
        assert data[1]["asset_name"] == "Apple Inc."
        assert {"side", "quantity", "price", "timestamp", "tob_eur", "cgt_eur"} <= set(data[0])

    def test_limit_returns_the_latest_trades_newest_first(self, client, seeded):
        data = client.get("/api/profiles/1/history", params={"limit": 2}).json()

        assert [t["comment"] for t in data] == ["t3", "t2"]

    def test_limit_larger_than_history(self, client, seeded):
        assert len(client.get("/api/profiles/1/history", params={"limit": 500}).json()) == 4

    @pytest.mark.parametrize("limit", [0, -1, 501])
    def test_invalid_limit_is_422(self, client, seeded, limit):
        assert client.get("/api/profiles/1/history", params={"limit": limit}).status_code == 422

    def test_unknown_profile_is_404(self, client, seeded):
        """Avant : AttributeError sur None -> 500"""
        assert client.get("/api/profiles/99/history").status_code == 404

    def test_profile_without_trades(self, client, seeded):
        with seeded() as s:
            s.add(User(id=3, name="carol", tax_regime="BE"))
            s.commit()

        assert client.get("/api/profiles/3/history").json() == []

    def test_query_count_does_not_grow_with_trades(self, client, seeded):
        with count_selects() as four_trades:
            client.get("/api/profiles/1/history")

        with seeded() as s:
            for i in range(20):
                s.add(Trade(user_id=1, asset_id=1, side="BUY", quantity=1.0, price=1.0, comment=f"x{i}"))
            s.commit()

        with count_selects() as twenty_four:
            assert len(client.get("/api/profiles/1/history").json()) == 24

        assert len(twenty_four) == len(four_trades)


class TestPositionsAndOrders:
    def test_positions_use_the_loaded_asset(self, client, seeded):
        with patch("api.main.get_price_for", side_effect=lambda a: {"BTC": 60000.0, "AAPL": 110.0}[a.symbol]):
            data = client.get("/api/profiles/1/positions").json()

        assert {p["symbol"]: p["current_price"] for p in data} == {"BTC": 60000.0, "AAPL": 110.0}
        btc = next(p for p in data if p["symbol"] == "BTC")
        assert btc["pnl_amount"] == 5000.0  # 0.5 * 60000 - 25000

    def test_positions_without_price_are_left_out(self, client, seeded):
        with patch("api.main.get_price_for", side_effect=lambda a: None if a.symbol == "BTC" else 110.0):
            assert [p["symbol"] for p in client.get("/api/profiles/1/positions").json()] == ["AAPL"]

    def test_positions_query_count_is_constant(self, client, seeded):
        with patch("api.main.get_price_for", return_value=100.0), count_selects() as queries:
            client.get("/api/profiles/1/positions")

        assert len(queries) == 1  # positions + assets en une jointure

    def test_orders_list_and_query_count(self, client, seeded):
        with count_selects() as queries:
            data = client.get("/api/profiles/1/orders").json()

        assert sorted((o["symbol"], o["type"]) for o in data) == [("AAPL", "TAKE_PROFIT"), ("BTC", "STOP_LOSS")]
        assert len(queries) == 1

    def test_orders_keep_the_precision_of_a_cheap_asset(self, client, seeded):
        with seeded() as s:
            s.add(Order(user_id=2, asset_id=1, order_type="STOP_LOSS", target_percentage=1.0, trigger_price=0.1298884, quantity=1.0))
            s.commit()

        assert client.get("/api/profiles/2/orders").json()[0]["trigger_price"] == 0.129888


class TestCheckTriggers:
    def test_orders_load_with_asset_and_user_in_one_query(self, seeded):
        with seeded() as s, patch("api.services.orders.get_price_for", return_value=None), count_selects() as queries:
            check_triggers(s)  # prix inconnu : aucun ordre ne se déclenche

        assert len(queries) == 1

    def test_one_price_per_asset_per_run(self, seeded):
        """Deux profils avec un ordre sur le même asset : un seul prix cherché"""
        with seeded() as s:
            s.add(UserAsset(user_id=2, asset_id=1, quantity=1.0))
            s.add(Order(user_id=2, asset_id=1, order_type="STOP_LOSS", target_percentage=-5.0, trigger_price=1.0, quantity=1.0))
            s.commit()

            symbols = []

            def fake_price(asset, strict=False):
                symbols.append((asset.symbol, strict))
                return 60000.0

            with patch("api.services.orders.get_price_for", side_effect=fake_price):
                check_triggers(s)  # rien ne se déclenche (SL à 50000 / 1, TP AAPL à 110)

        # un prix par asset, et strict : un ordre ne se déclenche pas sur le cache ~30 min d'un marché fermé
        assert sorted(symbols) == [("AAPL", True), ("BTC", True)]

    def test_triggered_order_still_sells(self, seeded):
        with seeded() as s:
            s.add(UserAsset(user_id=1, asset_id=1, quantity=0.5))
            s.commit()

            sold = []

            def fake_sell(user, asset, **kwargs):
                sold.append((user.name, asset.symbol, kwargs["amount_asset"]))

            with patch("api.services.orders.get_price_for", return_value=40000.0), \
                 patch("api.services.orders.sell_asset", side_effect=fake_sell):
                check_triggers(s)  # BTC sous le stop-loss de 50000

        assert sold == [("alice", "BTC", 0.5)]

    def test_deleted_opposite_order_does_not_stop_the_run(self, seeded):
        """Le SL d'alice se déclenche et supprime son TP (même position) puis commit. Arrivé au TP supprimé, relire
        ses attributs levait ObjectDeletedError hors du try : tout le passage s'arrêtait et l'ordre de bob attendait."""
        with seeded() as s:
            s.add(UserAsset(user_id=1, asset_id=1, quantity=0.5))
            s.add(UserAsset(user_id=2, asset_id=1, quantity=1.0))
            # TP d'alice sur BTC, après son SL : supprimé quand le SL se déclenche
            s.add(Order(user_id=1, asset_id=1, order_type="TAKE_PROFIT", target_percentage=10.0, trigger_price=1.0, quantity=0.5))
            s.add(Order(user_id=2, asset_id=1, order_type="STOP_LOSS", target_percentage=-5.0, trigger_price=50000.0, quantity=1.0))
            s.commit()

            sold = []

            def fake_sell(user, asset, **kwargs):
                sold.append((user.name, asset.symbol, kwargs["amount_asset"]))

            with patch("api.services.orders.get_price_for", return_value=40000.0), \
                 patch("api.services.orders.sell_asset", side_effect=fake_sell):
                check_triggers(s)

            remaining = s.query(Order).count()

        assert sold == [("alice", "BTC", 0.5), ("bob", "BTC", 1.0)]
        assert remaining == 0  # AAPL d'alice : plus de position, ordre supprimé aussi
