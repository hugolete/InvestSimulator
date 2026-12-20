"""Boucle de prix en arrière-plan : clôture de la veille en cache, variation 24h Binance, marchés fermés ralentis."""
import asyncio
import time
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from api.services import binance_ws, finnhub_ws, prices


def minute_bars(end, n=5, price=100.0):
    """DataFrame 1 minute se terminant à `end` (comme yfinance : index tz-aware)."""
    index = pd.date_range(end=end, periods=n, freq="1min")

    return pd.DataFrame({"Close": [price] * n}, index=index)


def daily_bars(closes, end=None):
    """Clôtures journalières dont la dernière ligne est le jour `end` (défaut : DAY_1), à minuit heure de la place,
    comme yfinance : la dernière ligne est le jour de bourse en cours."""
    end = DAY_1 if end is None else end
    index = pd.date_range(end=end.normalize(), periods=len(closes), freq="D")

    return pd.DataFrame({"Close": closes}, index=index)


def fake_asset(symbol, type_, id_):
    a = MagicMock()
    a.symbol, a.type, a.id = symbol, type_, id_

    return a


NOW = pd.Timestamp.now(tz="UTC")
DAY_1 = pd.Timestamp("2024-03-04 15:30", tz="America/New_York")
DAY_2 = pd.Timestamp("2024-03-05 15:30", tz="America/New_York")


# ─────────────────────────────────────────────
# Clôture de la veille : une fois par jour de bourse
# ─────────────────────────────────────────────
class TestPreviousCloseCache:
    def test_downloaded_once_per_trading_day(self):
        with patch("api.services.prices.get_histories", return_value={"AAPL": daily_bars([90.0, 95.0, 97.0])}) as dl:
            first = prices.get_previous_closes(["AAPL"], {"AAPL": DAY_1})
            second = prices.get_previous_closes(["AAPL"], {"AAPL": DAY_1})

        assert first == second == {"AAPL": 95.0}  # l'avant-dernière clôture
        dl.assert_called_once()

    def test_downloaded_again_when_trading_day_changes(self):
        with patch("api.services.prices.get_histories",
                   side_effect=[{"AAPL": daily_bars([90.0, 95.0, 97.0])},
                                {"AAPL": daily_bars([95.0, 97.0, 99.0], end=DAY_2)}]) as dl:
            assert prices.get_previous_closes(["AAPL"], {"AAPL": DAY_1}) == {"AAPL": 95.0}
            assert prices.get_previous_closes(["AAPL"], {"AAPL": DAY_2}) == {"AAPL": 97.0}

        assert dl.call_count == 2

    def test_unknown_trading_day_keeps_known_value(self):
        """Pas de bougie 1 minute ce tour-ci : on garde la clôture connue au lieu de retélécharger"""
        with patch("api.services.prices.get_histories", return_value={"AAPL": daily_bars([90.0, 95.0, 97.0])}) as dl:
            prices.get_previous_closes(["AAPL"], {"AAPL": DAY_1})
            assert prices.get_previous_closes(["AAPL"], {}) == {"AAPL": 95.0}

        dl.assert_called_once()

    def test_only_missing_tickers_are_downloaded(self):
        with patch("api.services.prices.get_histories",
                   side_effect=lambda syms, period, interval: {s: daily_bars([1.0, 2.0, 3.0]) for s in syms}) as dl:
            prices.get_previous_closes(["AAPL"], {"AAPL": DAY_1})
            prices.get_previous_closes(["AAPL", "MSFT"], {"AAPL": DAY_1, "MSFT": DAY_1})

        assert dl.call_args_list[1].args[0] == ["MSFT"]

    def test_failed_download_is_retried_next_time(self):
        with patch("api.services.prices.get_histories",
                   side_effect=[{"AAPL": pd.DataFrame()}, {"AAPL": daily_bars([90.0, 95.0, 97.0])}]) as dl:
            assert prices.get_previous_closes(["AAPL"], {"AAPL": DAY_1}) == {"AAPL": None}
            assert prices.get_previous_closes(["AAPL"], {"AAPL": DAY_1}) == {"AAPL": 95.0}

        assert dl.call_count == 2

    def test_daily_row_of_today_not_published_yet(self):
        """Juste après l'ouverture : bougies 1 minute du jour, mais pas encore de ligne journalière du jour.
        La dernière ligne est alors déjà la veille : c'est elle la clôture de la veille, pas l'avant-dernière."""
        with patch("api.services.prices.get_histories",
                   return_value={"AAPL": daily_bars([90.0, 95.0, 97.0], end=DAY_1)}):
            assert prices.get_previous_closes(["AAPL"], {"AAPL": DAY_2}) == {"AAPL": 97.0}

    def test_lagging_daily_row_is_not_cached_wrong_for_the_day(self):
        """La valeur gardée pour le jour est la bonne : pas de clôture d'avant-hier figée toute la journée"""
        with patch("api.services.prices.get_histories",
                   return_value={"AAPL": daily_bars([90.0, 95.0, 97.0], end=DAY_1)}) as dl:
            prices.get_previous_closes(["AAPL"], {"AAPL": DAY_2})
            assert prices.get_previous_closes(["AAPL"], {"AAPL": DAY_2}) == {"AAPL": 97.0}

        dl.assert_called_once()

    def test_single_daily_row_before_today_is_enough(self):
        with patch("api.services.prices.get_histories", return_value={"AAPL": daily_bars([97.0], end=DAY_1)}):
            assert prices.get_previous_closes(["AAPL"], {"AAPL": DAY_2}) == {"AAPL": 97.0}

    def test_single_daily_row_of_today_has_no_previous_close(self):
        with patch("api.services.prices.get_histories", return_value={"AAPL": daily_bars([97.0], end=DAY_1)}):
            assert prices.get_previous_closes(["AAPL"], {"AAPL": DAY_1}) == {"AAPL": None}

    def test_unknown_trading_day_uses_second_to_last_row(self):
        with patch("api.services.prices.get_histories", return_value={"AAPL": daily_bars([90.0, 95.0, 97.0])}):
            assert prices.get_previous_closes(["AAPL"], {}) == {"AAPL": 95.0}


class TestBulkPercentages:
    def test_stock_percentage_uses_cached_previous_close(self):
        db = MagicMock()
        db.query.return_value.all.return_value = [fake_asset("AAPL", "stock", 2)]

        with patch("api.services.prices.get_histories", return_value={"AAPL": daily_bars([90.0, 100.0, 105.0])}) as dl, \
             patch("api.services.prices.get_price_for", return_value=110.0):
            first = prices.calculate_percentage_bulk(db, {"AAPL": DAY_1})
            second = prices.calculate_percentage_bulk(db, {"AAPL": DAY_1})

        assert first == second == [{"symbol": "AAPL", "percentage": 10.0}]
        dl.assert_called_once()

    def test_stock_without_previous_close_is_zero(self):
        db = MagicMock()
        db.query.return_value.all.return_value = [fake_asset("AAPL", "stock", 2)]

        with patch("api.services.prices.get_histories", return_value={"AAPL": pd.DataFrame()}), \
             patch("api.services.prices.get_price_for", return_value=110.0):
            assert prices.calculate_percentage_bulk(db) == [{"symbol": "AAPL", "percentage": 0.0}]

    def test_crypto_percentage_comes_from_binance_stream(self):
        db = MagicMock()
        db.query.return_value.all.return_value = [fake_asset("BTC", "crypto", 1)]
        binance_ws.changes["BTCUSDT"] = -1.2345

        with patch("api.services.prices.get_price_history") as history, \
             patch("api.services.prices.get_price_for") as price:
            result = prices.calculate_percentage_bulk(db)

        assert result == [{"symbol": "BTC", "percentage": -1.23}]
        history.assert_not_called()  # plus d'appel REST Binance
        price.assert_not_called()

    def test_crypto_falls_back_to_candles_before_first_stream_message(self):
        db = MagicMock()
        db.query.return_value.all.return_value = [fake_asset("BTC", "crypto", 1)]

        with patch("api.services.prices.get_price_history", return_value=100.0), \
             patch("api.services.prices.get_price_for", return_value=110.0):
            assert prices.calculate_percentage_bulk(db) == [{"symbol": "BTC", "percentage": 10.0}]


# ─────────────────────────────────────────────
# get_price_for (sans session) / get_prix (par id)
# ─────────────────────────────────────────────
class TestGetPriceFor:
    def test_by_type_without_opening_a_session(self):
        with patch("api.services.prices.SessionLocal") as session, \
             patch("api.services.prices.get_crypto_price", return_value=60000.0) as crypto, \
             patch("api.services.prices.get_stock_price", return_value=200.0) as stock:
            assert prices.get_price_for(fake_asset("BTC", "crypto", 1)) == 60000.0
            assert prices.get_price_for(fake_asset("AAPL", "stock", 2)) == 200.0
            assert prices.get_price_for(fake_asset("BZ=F", "commodity", 3)) == 200.0
            assert prices.get_price_for(fake_asset("USD", "currency", 4)) == 1.0

        crypto.assert_called_once_with("BTCUSDT")
        session.assert_not_called()

    def test_unknown_type_raises(self):
        with pytest.raises(Exception, match="Type d'asset invalide"):
            prices.get_price_for(fake_asset("X", "bond", 9))

    def test_get_prix_loads_the_asset_then_delegates(self, test_db):
        with patch("api.services.prices.get_crypto_price", return_value=61000.0):
            assert prices.get_prix(1) == 61000.0  # BTC (conftest)


# ─────────────────────────────────────────────
# Binance : variation 24h du flux
# ─────────────────────────────────────────────
class TestBinanceChange:
    def _run(self, messages):
        class Stop(Exception):
            pass

        class FakeSocket:
            def __init__(self):
                self.queue = list(messages)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def recv(self):
                if not self.queue:
                    raise Stop()

                return self.queue.pop(0)

        with pytest.raises(Stop):
            asyncio.run(binance_ws.run_socket(FakeSocket()))

    def test_stream_stores_price_and_24h_change(self):
        self._run([{"s": "BTCUSDT", "c": "60000.5", "P": "-2.50"}])

        assert binance_ws.get_crypto_price("BTCUSDT") == 60000.5
        assert binance_ws.get_crypto_change("BTCUSDT") == -2.5

    def test_message_without_change_keeps_previous_value(self):
        self._run([{"s": "BTCUSDT", "c": "60000", "P": "1.5"}, {"s": "BTCUSDT", "c": "60100"}])

        assert binance_ws.get_crypto_price("BTCUSDT") == 60100.0
        assert binance_ws.get_crypto_change("BTCUSDT") == 1.5

    def test_unknown_symbol_has_no_change(self):
        assert binance_ws.get_crypto_change("NOPEUSDT") is None


# ─────────────────────────────────────────────
# Marché fermé : ticker ralenti
# ─────────────────────────────────────────────
class TestMarketClosed:
    def test_recent_bar_means_open(self):
        assert not finnhub_ws.is_market_closed(NOW - pd.Timedelta(minutes=2))

    def test_delayed_feed_is_still_open(self):
        """Yahoo sert certaines places avec ~15 min de retard : ce n'est pas une fermeture"""
        assert not finnhub_ws.is_market_closed(NOW - pd.Timedelta(minutes=17))

    def test_old_bar_means_closed(self):
        assert finnhub_ws.is_market_closed(NOW - pd.Timedelta(hours=5))

    def test_unknown_bar_means_open(self):
        assert not finnhub_ws.is_market_closed(None)

    def test_naive_timestamp_is_read_as_utc(self):
        assert finnhub_ws.is_market_closed(pd.Timestamp("2020-01-01"))

    def test_closed_cache_lives_longer(self):
        assert finnhub_ws.stock_cache_max_age(True) > finnhub_ws.CLOSED_REFRESH_INTERVAL
        assert finnhub_ws.stock_cache_max_age(False) == finnhub_ws.STOCK_CACHE_MAX_AGE

    def test_quotes_return_price_and_last_bar_time(self):
        df = minute_bars(NOW, price=255.0)

        with patch("api.services.yahoo.fetch_history", return_value=df):
            quotes = finnhub_ws.get_stock_quotes(["AAPL"])

        assert quotes["AAPL"][0] == 255.0
        assert quotes["AAPL"][1] == df.index[-1]

    def test_quotes_without_data(self):
        with patch("api.services.yahoo.fetch_history", return_value=pd.DataFrame()):
            assert finnhub_ws.get_stock_quotes(["AAPL"]) == {"AAPL": (None, None)}


class TestSymbolsDue:
    def test_never_read_ticker_is_due(self):
        import api.main as main

        assert main.symbols_due(["AAPL"]) == ["AAPL"]

    def test_open_ticker_is_due_every_pass(self):
        import api.main as main

        main.stock_price_times["AAPL"] = time.monotonic()

        assert main.symbols_due(["AAPL"]) == ["AAPL"]

    def test_closed_ticker_is_skipped_until_interval(self):
        import api.main as main

        main.stock_market_closed.add("RHM.DE")
        main.stock_price_times["RHM.DE"] = time.monotonic() - 60

        assert main.symbols_due(["RHM.DE"]) == []

        main.stock_price_times["RHM.DE"] = time.monotonic() - finnhub_ws.CLOSED_REFRESH_INTERVAL - 1

        assert main.symbols_due(["RHM.DE"]) == ["RHM.DE"]

    def test_refresh_only_downloads_due_tickers(self):
        """Un ticker US ouvert est retéléchargé, un ticker européen fermé non"""
        import api.main as main

        main.stock_market_closed.add("RHM.DE")
        main.stock_price_times["RHM.DE"] = time.monotonic() - 60
        main.stock_price_times["AAPL"] = time.monotonic() - 90

        with patch("api.main.get_stock_quotes", return_value={"AAPL": (200.0, NOW)}) as quotes, \
             patch("api.main.calculate_percentage_bulk", return_value=[]), \
             patch("api.main.stock_price_cache", {"RHM.DE": 500.0}):
            main.refresh_stock_prices(["AAPL", "RHM.DE"])

            quotes.assert_called_once_with(["AAPL"])
            assert main.stock_price_cache == {"RHM.DE": 500.0, "AAPL": 200.0}  # la valeur du fermé est conservée

    def test_refresh_flags_closed_and_reopened_markets(self):
        import api.main as main

        old_bar = NOW - pd.Timedelta(hours=6)

        with patch("api.main.get_stock_quotes", return_value={"RHM.DE": (500.0, old_bar)}), \
             patch("api.main.calculate_percentage_bulk", return_value=[]), \
             patch("api.main.stock_price_cache", {}):
            main.refresh_stock_prices(["RHM.DE"])
            assert "RHM.DE" in main.stock_market_closed

            main.stock_price_times["RHM.DE"] -= finnhub_ws.CLOSED_REFRESH_INTERVAL + 1  # l'intervalle est écoulé

        with patch("api.main.get_stock_quotes", return_value={"RHM.DE": (501.0, NOW)}), \
             patch("api.main.calculate_percentage_bulk", return_value=[]), \
             patch("api.main.stock_price_cache", {}):
            main.refresh_stock_prices(["RHM.DE"])
            assert "RHM.DE" not in main.stock_market_closed

    def test_refresh_passes_last_bars_to_percentages(self):
        import api.main as main

        with patch("api.main.get_stock_quotes", return_value={"AAPL": (200.0, NOW)}), \
             patch("api.main.calculate_percentage_bulk", return_value=[]) as bulk, \
             patch("api.main.stock_price_cache", {}):
            main.refresh_stock_prices(["AAPL"])

        assert bulk.call_args.args[1] == {"AAPL": NOW}
