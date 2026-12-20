"""get_portfolio / get_performance / get_allocation / get_portfolio_by_asset_type sur la base en mémoire."""
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import event

from api.db.db import engine
from api.db.models import Asset, User, UserAsset
from api.services import profiles

PRICES = {"BTC": 60000.0, "AAPL": 200.0, "VWCE": 100.0, "BZ=F": 80.0, "USD": 1.0}


def fake_price_for(asset):
    return PRICES.get(asset.symbol)


@pytest.fixture
def portfolio_db(test_db):
    """BTC, USD, AAPL (conftest) + un ETF et une matière première, et un profil vide."""
    with test_db() as s:
        s.add_all([
            Asset(id=70, symbol="VWCE", name="Vanguard FTSE All-World", type="etf", sector=None),
            Asset(id=80, symbol="BZ=F", name="Brent", type="commodity", sector=None),
        ])
        s.add(User(id=1, name="alice", tax_regime="BE"))
        s.commit()

    return test_db


def hold(session, symbol, quantity, user_id=1):
    asset_id = session.query(Asset).filter_by(symbol=symbol).first().id
    session.add(UserAsset(user_id=user_id, asset_id=asset_id, quantity=quantity))
    session.commit()


@contextmanager
def priced():
    with patch("api.services.profiles.get_price_for", side_effect=fake_price_for) as p:
        yield p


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


class TestGetPortfolio:
    def test_values_performance_and_allocation(self, portfolio_db):
        with portfolio_db() as s:
            hold(s, "USD", 1000.0)
            hold(s, "BTC", 0.01)    # 600 $
            hold(s, "AAPL", 2.0)    # 400 $
            hold(s, "VWCE", 5.0)    # 500 $

            with priced():
                result = profiles.get_portfolio(1, s)

        assert result["profileName"] == "alice"
        assert result["total_worth"] == pytest.approx(2500.0)
        assert result["performance"] == pytest.approx(25.0)  # 2500 / 2000 - 100
        assert result["allocation"] == {
            "crypto": pytest.approx(24.0), "currency": pytest.approx(40.0),
            "stock": pytest.approx(16.0), "etf": pytest.approx(20.0),
        }

        by_symbol = {a["symbol"]: a for a in result["assets"]}
        assert by_symbol["BTC"]["sector"] == "Crypto"
        assert by_symbol["VWCE"]["sector"] == "ETF"
        assert by_symbol["AAPL"]["sector"] == "Technology"
        assert by_symbol["AAPL"]["worth"] == pytest.approx(400.0)
        assert by_symbol["AAPL"]["quantity"] == 2.0

    def test_zero_quantity_is_not_listed_nor_priced(self, portfolio_db):
        """Régression : get_portfolio ne liste pas les assets à quantité 0, et ne cherche pas leur prix"""
        with portfolio_db() as s:
            hold(s, "USD", 100.0)
            hold(s, "BTC", 0.0)
            hold(s, "AAPL", 0.000000001)  # poussière, mais > 0 : listée

            with priced() as price:
                result = profiles.get_portfolio(1, s)

        assert {a["symbol"] for a in result["assets"]} == {"USD", "AAPL"}
        assert {c.args[0].symbol for c in price.call_args_list} == {"USD", "AAPL"}

    def test_unpriced_asset_is_worth_zero(self, portfolio_db):
        with portfolio_db() as s:
            hold(s, "USD", 100.0)
            hold(s, "BTC", 1.0)

            with patch("api.services.profiles.get_price_for", side_effect=lambda a: None if a.symbol == "BTC" else 1.0):
                result = profiles.get_portfolio(1, s)

        assert result["total_worth"] == 100.0

    def test_returns_a_dict(self, portfolio_db):
        """Régression : get_portfolio retournait une liste, maintenant c'est un dict"""
        with portfolio_db() as s:
            hold(s, "USD", 100.0)

            with priced():
                result = profiles.get_portfolio(1, s)

        assert isinstance(result, dict)
        assert {"profileName", "assets", "total_worth", "performance", "allocation"} <= set(result)

    def test_empty_portfolio_raises_400(self, portfolio_db):
        with portfolio_db() as s, priced(), pytest.raises(HTTPException) as exc:
            profiles.get_portfolio(1, s)

        assert exc.value.status_code == 400

    def test_unknown_user_raises_404(self, portfolio_db):
        with portfolio_db() as s, priced(), pytest.raises(HTTPException) as exc:
            profiles.get_portfolio(99, s)

        assert exc.value.status_code == 404

    def test_other_users_holdings_are_ignored(self, portfolio_db):
        with portfolio_db() as s:
            s.add(User(id=2, name="bob", tax_regime="BE"))
            s.commit()
            hold(s, "USD", 100.0, user_id=1)
            hold(s, "BTC", 5.0, user_id=2)

            with priced():
                result = profiles.get_portfolio(1, s)

        assert result["total_worth"] == 100.0

    def test_commodity_counts_in_total_but_has_no_allocation_bucket(self, portfolio_db):
        """Avant : détenir une matière première (BZ=F) faisait planter la répartition (KeyError)"""
        with portfolio_db() as s:
            hold(s, "USD", 100.0)
            hold(s, "BZ=F", 1.0)   # 80 $

            with priced():
                result = profiles.get_portfolio(1, s)

        assert result["total_worth"] == pytest.approx(180.0)
        assert result["allocation"]["currency"] == pytest.approx(100.0 / 180.0 * 100)
        assert set(result["allocation"]) == {"crypto", "currency", "stock", "etf"}

    def test_query_count_does_not_grow_with_holdings(self, portfolio_db):
        """Avant : ~9 + 2N + 3M requêtes ; maintenant le nombre de positions ne change plus rien"""
        with portfolio_db() as s:
            hold(s, "USD", 1000.0)

            with priced(), count_selects() as one_holding:
                profiles.get_portfolio(1, s)

            hold(s, "BTC", 0.01)
            hold(s, "AAPL", 2.0)
            hold(s, "VWCE", 5.0)
            hold(s, "BZ=F", 1.0)

            with priced(), count_selects() as five_holdings:
                profiles.get_portfolio(1, s)

        assert len(five_holdings) == len(one_holding)
        assert len(five_holdings) <= 8


class TestStandaloneViews:
    def test_performance(self, portfolio_db):
        with portfolio_db() as s:
            hold(s, "BTC", 0.05)  # 3000 $

            with priced():
                # (3000 / 2000) * 100 - 100 = 50 %
                assert profiles.get_performance(1, 2000, s) == pytest.approx(50.0)

    def test_performance_of_empty_portfolio_is_minus_100(self, portfolio_db):
        with portfolio_db() as s, priced():
            assert profiles.get_performance(1, 2000, s) == -100.0

    def test_performance_unknown_user(self, portfolio_db):
        with portfolio_db() as s, priced(), pytest.raises(HTTPException) as exc:
            profiles.get_performance(99, 2000, s)

        assert exc.value.status_code == 404

    def test_allocation_sums_to_100(self, portfolio_db):
        with portfolio_db() as s:
            hold(s, "BTC", 1.0)       # 60000 $
            hold(s, "USD", 30000.0)

            with priced():
                result = profiles.get_allocation(1, s)

        assert sum(result.values()) == pytest.approx(100.0)
        assert result["crypto"] == pytest.approx(200 / 3)

    def test_allocation_of_empty_portfolio_raises_400(self, portfolio_db):
        with portfolio_db() as s, priced(), pytest.raises(HTTPException) as exc:
            profiles.get_allocation(1, s)

        assert exc.value.status_code == 400

    def test_allocation_unknown_user(self, portfolio_db):
        with portfolio_db() as s, priced(), pytest.raises(HTTPException) as exc:
            profiles.get_allocation(99, s)

        assert exc.value.status_code == 404

    def test_by_asset_type_has_the_four_types(self, portfolio_db):
        with portfolio_db() as s, priced():
            result = profiles.get_portfolio_by_asset_type(1, s)

        assert result == {"crypto": 0, "currency": 0, "stock": 0, "etf": 0}

    def test_by_asset_type_values(self, portfolio_db):
        with portfolio_db() as s:
            hold(s, "BTC", 1.0)
            hold(s, "BZ=F", 1.0)  # type sans catégorie : ignoré, ne plante plus

            with priced():
                result = profiles.get_portfolio_by_asset_type(1, s)

        assert result["crypto"] == 60000.0
        assert result["stock"] == 0
