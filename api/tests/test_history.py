"""Historique des prix : cache, plages téléchargées réduites, périodes en parallèle, échecs mémorisés."""
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest

from api.services import finnhub_ws, prices


def stock(symbol="AAPL"):
    return SimpleNamespace(id=60, symbol=symbol, type="stock")


def crypto(symbol="BTC"):
    return SimpleNamespace(id=1, symbol=symbol, type="crypto")


def recent_bars(freq, n=300, price=100.0):
    """Bougies récentes (tz-aware) comme yfinance, assez nombreuses pour couvrir toutes les périodes."""
    index = pd.date_range(end=pd.Timestamp.now(tz="UTC"), periods=n, freq=freq)

    return pd.DataFrame({"Close": [price] * n}, index=index)


# ─────────────────────────────────────────────
# get_stock_history : ce qui est téléchargé
# ─────────────────────────────────────────────
class TestStockHistoryDownloads:
    def _calls(self, period, full_history=False):
        calls = []

        def fake_fetch(symbol, period, interval):
            calls.append((period, interval))
            return recent_bars("1D" if interval in ("1d", "1wk", "1mo") else "5min")

        with patch("api.services.yahoo.fetch_history", side_effect=fake_fetch), \
             patch("api.services.finnhub_ws.get_stock_price", return_value=100.0):
            finnhub_ws.get_stock_history("AAPL", period, full_history=full_history)

        return calls

    def test_yesterday_price_downloads_only_daily_bars(self):
        """Avant : téléchargeait 60 jours de bougies de 15 minutes, puis les jetait"""
        assert self._calls("1d") == [("5d", "1d")]

    def test_full_1d_chart_still_uses_intraday_bars(self):
        assert self._calls("1d", full_history=True) == [("5d", "15m")]

    @pytest.mark.parametrize("period, expected", [
        ("1h", ("5d", "1m")), ("12h", ("5d", "5m")), ("1w", ("1mo", "1h")),
        ("1m", ("3mo", "1d")), ("6m", ("1y", "1d")), ("1y", ("5y", "1wk")), ("5y", ("10y", "1mo")),
    ])
    def test_download_range_matches_the_period(self, period, expected):
        assert self._calls(period) == [expected]


# ─────────────────────────────────────────────
# Cache de get_price_history
# ─────────────────────────────────────────────
class TestHistoryCache:
    def test_second_call_does_not_download(self):
        with patch("api.services.prices.get_stock_history", return_value=95.0) as dl:
            assert prices.get_price_history(stock(), "1w") == 95.0
            assert prices.get_price_history(stock(), "1w") == 95.0

        dl.assert_called_once()

    def test_periods_and_symbols_are_cached_separately(self):
        with patch("api.services.prices.get_stock_history", return_value=95.0) as dl:
            prices.get_price_history(stock(), "1w")
            prices.get_price_history(stock(), "1m")
            prices.get_price_history(stock("MSFT"), "1w")

        assert dl.call_count == 3

    def test_expired_entry_is_downloaded_again(self):
        with patch("api.services.prices.get_stock_history", side_effect=[95.0, 96.0]) as dl:
            assert prices.get_price_history(stock(), "1h") == 95.0

            key = ("AAPL", "1h", False)
            prices._history_cache[key] = (95.0, time.monotonic() - prices.HISTORY_TTL["1h"] - 1)

            assert prices.get_price_history(stock(), "1h") == 96.0

        assert dl.call_count == 2

    def test_short_periods_expire_before_long_ones(self):
        assert prices.HISTORY_TTL["1h"] < prices.HISTORY_TTL["1w"] < prices.HISTORY_TTL["1y"]

    def test_errors_are_not_cached(self):
        with patch("api.services.prices.get_stock_history", side_effect=[RuntimeError("yahoo"), 95.0]) as dl:
            with pytest.raises(RuntimeError):
                prices.get_price_history(stock(), "1w")

            assert prices.get_price_history(stock(), "1w") == 95.0

        assert dl.call_count == 2

    def test_full_history_latest_price_is_never_cached(self):
        """Les bougies sont gardées, mais le prix affiché sur le graphique reste en direct"""
        frame = recent_bars("1D")

        with patch("api.services.prices.get_stock_history", return_value=(frame, 1.0)) as dl, \
             patch("api.services.prices.get_price_for", side_effect=[101.0, 102.0]):
            first = prices.get_price_history(stock(), "1m", full_history=True)
            second = prices.get_price_history(stock(), "1m", full_history=True)

        dl.assert_called_once()
        assert first == (frame, 101.0)
        assert second == (frame, 102.0)

    def test_full_and_plain_history_do_not_share_an_entry(self):
        with patch("api.services.prices.get_stock_history", side_effect=[95.0, (recent_bars("1D"), 1.0)]) as dl, \
             patch("api.services.prices.get_price_for", return_value=100.0):
            assert prices.get_price_history(stock(), "1m") == 95.0
            data, latest = prices.get_price_history(stock(), "1m", full_history=True)

        assert dl.call_count == 2
        assert latest == 100.0

    def test_crypto_uses_the_same_cache(self):
        candles = [{"timestamp": 1, "open": 59000.0, "close": 60000.0}]

        with patch("api.services.prices.get_binance_history", return_value=candles) as dl:
            assert prices.get_price_history(crypto(), "1w") == 59000.0
            assert prices.get_price_history(crypto(), "1w") == 59000.0

        dl.assert_called_once()

    def test_other_asset_types_are_not_downloaded(self):
        currency = SimpleNamespace(id=4, symbol="USD", type="currency")

        with patch("api.services.prices.get_stock_history") as dl:
            assert prices.get_price_history(currency, "1w") == 0

        dl.assert_not_called()

    def test_cache_purges_expired_entries_when_full(self):
        old = time.monotonic() - 100_000

        with patch.object(prices, "HISTORY_CACHE_MAX_ENTRIES", 3), \
             patch("api.services.prices.get_stock_history", return_value=95.0):
            for i in range(3):
                prices._history_cache[(f"OLD{i}", "1h", False)] = (1.0, old)

            prices.get_price_history(stock(), "1w")

        assert list(prices._history_cache) == [("AAPL", "1w", False)]


# ─────────────────────────────────────────────
# /api/prices/history : périodes en parallèle et paramètre `periods`
# ─────────────────────────────────────────────
class TestHistoryEndpoint:
    def test_all_periods_by_default(self, client):
        with patch("api.main.get_price_history", return_value=50000.0), \
             patch("api.main.get_price_for", return_value=60000.0):
            data = client.get("/api/prices/history/BTC").json()

        assert set(data["history"]) == {"1h", "12h", "1d", "1w", "1m", "6m", "1y", "5y", "now"}
        assert data["history"]["now"] == 60000.0
        assert data["symbol"] == "BTC"

    def test_periods_parameter_limits_the_downloads(self, client):
        with patch("api.main.get_price_history", return_value=50000.0) as history, \
             patch("api.main.get_price_for", return_value=60000.0):
            data = client.get("/api/prices/history/BTC", params={"periods": "1h, 1d,1w,1m"}).json()

        assert set(data["history"]) == {"1h", "1d", "1w", "1m", "now"}
        assert history.call_count == 4

    def test_unknown_period_is_refused(self, client):
        with patch("api.main.get_price_history") as history:
            response = client.get("/api/prices/history/BTC", params={"periods": "1h,3y"})

        assert response.status_code == 400
        assert "3y" in response.json()["detail"]
        history.assert_not_called()

    def test_unknown_asset_is_404(self, client):
        assert client.get("/api/prices/history/NOPE").status_code == 404

    def test_a_failing_period_gives_400(self, client):
        def flaky(asset, period):
            if period == "5y":
                raise RuntimeError("boom")

            return 1.0

        with patch("api.main.get_price_history", side_effect=flaky), \
             patch("api.main.get_price_for", return_value=2.0):
            response = client.get("/api/prices/history/BTC")

        assert response.status_code == 400
        assert "boom" in response.json()["detail"]

    def test_periods_are_fetched_in_parallel(self, client):
        """Les 8 périodes doivent être en cours en même temps : en série, la barrière ne se débloquerait jamais"""
        barrier = threading.Barrier(8, timeout=5)

        def wait_for_everyone(asset, period):
            barrier.wait()
            return 1.0

        with patch("api.main.get_price_history", side_effect=wait_for_everyone), \
             patch("api.main.get_price_for", return_value=2.0):
            response = client.get("/api/prices/history/BTC")

        assert response.status_code == 200

    def test_percentage_endpoint_reuses_now_from_the_history(self, client):
        """Un seul prix actuel : celui de l'historique (avant : un second get_prix)"""
        with patch("api.main.get_price_history", return_value=50000.0), \
             patch("api.main.get_price_for", return_value=60000.0) as price, \
             patch("api.main.get_prix") as get_prix:
            data = client.get("/api/prices/percentage/BTC").json()

        assert data["1h"] == 20.0  # (60000 - 50000) / 50000
        assert "now" not in data
        price.assert_called_once()
        get_prix.assert_not_called()

    def test_percentage_endpoint_honours_periods(self, client):
        with patch("api.main.get_price_history", return_value=50000.0) as history, \
             patch("api.main.get_price_for", return_value=60000.0):
            data = client.get("/api/prices/percentage/BTC", params={"periods": "1h,1d,1w,1m"}).json()

        assert set(data) == {"1h", "1d", "1w", "1m"}
        assert history.call_count == 4

    def test_percentage_endpoint_unknown_period_is_400(self, client):
        assert client.get("/api/prices/percentage/BTC", params={"periods": "2h"}).status_code == 400

    def test_percentage_endpoint_unknown_asset_is_404(self, client):
        assert client.get("/api/prices/percentage/NOPE").status_code == 404


# ─────────────────────────────────────────────
# Prix direct : les échecs sont retenus (moins longtemps que les succès)
# ─────────────────────────────────────────────
class TestDirectFailureCache:
    def _fetch(self, close):
        df = pd.DataFrame({"Close": [close]}) if close is not None else pd.DataFrame()

        return patch("api.services.yahoo.fetch_history", return_value=df)

    def test_failure_is_remembered(self):
        """Ticker sans données (ex. BZ=F) : un seul téléchargement, pas un par appel"""
        with self._fetch(None) as dl:
            assert finnhub_ws.get_stock_price("BZ=F") is None
            assert finnhub_ws.get_stock_price("BZ=F") is None
            assert finnhub_ws.get_stock_price("BZ=F") is None

        dl.assert_called_once()

    def test_failure_is_retried_after_its_ttl(self):
        with self._fetch(None) as dl:
            finnhub_ws.get_stock_price("BZ=F")
            finnhub_ws.direct_prices["BZ=F"] = (None, time.monotonic() - finnhub_ws.DIRECT_FAILURE_TTL - 1)
            finnhub_ws.get_stock_price("BZ=F")

        assert dl.call_count == 2

    def test_failure_ttl_is_bounded(self):
        """Pas plus court qu'un succès (sinon rien n'est évité), pas plus de 5 min (un achat refusé ne reste pas bloqué)"""
        assert finnhub_ws.DIRECT_FAILURE_TTL >= finnhub_ws.DIRECT_PRICE_TTL
        assert finnhub_ws.DIRECT_FAILURE_TTL <= 300

    def test_recovered_ticker_returns_a_price_after_the_failure_expires(self):
        finnhub_ws.direct_prices["AAPL"] = (None, time.monotonic() - finnhub_ws.DIRECT_FAILURE_TTL - 1)

        with self._fetch(198.0):
            assert finnhub_ws.get_stock_price("AAPL") == 198.0

        assert finnhub_ws.direct_prices["AAPL"][0] == 198.0

    def test_failure_is_never_stored_as_a_finnhub_price(self):
        with self._fetch(None):
            finnhub_ws.get_stock_price("BZ=F")

        assert "BZ=F" not in finnhub_ws.prices


# ─────────────────────────────────────────────
# Prix strict (trades, ordres) : jamais le cache ~30 min d'un marché fermé
# ─────────────────────────────────────────────
def minute_bars_ending(end, price):
    index = pd.date_range(end=end, periods=5, freq="1min")

    return pd.DataFrame({"Close": [price] * 5}, index=index)


class TestStrictPrice:
    def _closed_ticker_cached(self, age, price=100.0, symbol="RHM.DE"):
        """Ticker déclaré fermé, dont le cache yfinance a `age` secondes"""
        import api.main as main

        main.stock_price_cache[symbol] = price
        main.stock_price_times[symbol] = time.monotonic() - age
        main.stock_market_closed.add(symbol)

        return main

    def _fetch(self, end, price):
        return patch("api.services.yahoo.fetch_history", return_value=minute_bars_ending(end, price))

    def test_display_still_uses_the_long_closed_cache(self):
        self._closed_ticker_cached(age=600)

        with self._fetch(pd.Timestamp.now(tz="UTC"), 120.0) as dl:
            assert finnhub_ws.get_stock_price("RHM.DE") == 100.0

        dl.assert_not_called()  # l'optimisation reste pour l'affichage

    def test_trade_does_not_use_a_closed_cache_older_than_the_normal_max_age(self):
        self._closed_ticker_cached(age=600)

        with self._fetch(pd.Timestamp.now(tz="UTC"), 120.0) as dl:
            assert finnhub_ws.get_stock_price("RHM.DE", strict=True) == 120.0

        dl.assert_called_once()

    def test_trade_uses_a_recent_closed_cache(self):
        self._closed_ticker_cached(age=30)

        with self._fetch(pd.Timestamp.now(tz="UTC"), 120.0) as dl:
            assert finnhub_ws.get_stock_price("RHM.DE", strict=True) == 100.0

        dl.assert_not_called()

    def test_reopened_market_goes_back_to_the_90s_refresh(self):
        """La requête stricte voit une bougie récente : cache mis à jour, le ticker n'est plus « fermé »"""
        main = self._closed_ticker_cached(age=600)

        with self._fetch(pd.Timestamp.now(tz="UTC"), 120.0):
            finnhub_ws.get_stock_price("RHM.DE", strict=True)

        assert "RHM.DE" not in main.stock_market_closed
        assert main.stock_price_cache["RHM.DE"] == 120.0
        assert time.monotonic() - main.stock_price_times["RHM.DE"] < 5
        assert main.stock_last_bars["RHM.DE"] is not None

    def test_still_closed_market_stays_closed(self):
        main = self._closed_ticker_cached(age=600)

        with self._fetch(pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=10), 100.0):
            assert finnhub_ws.get_stock_price("RHM.DE", strict=True) == 100.0

        assert "RHM.DE" in main.stock_market_closed
        assert time.monotonic() - main.stock_price_times["RHM.DE"] >= 600  # cache de la boucle pas touché

    def test_direct_price_is_reused_by_the_next_strict_call(self):
        """Le watcher passe toutes les minutes : le prix direct (60s) évite un téléchargement par passage et par ordre"""
        self._closed_ticker_cached(age=600)

        with self._fetch(pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=10), 100.0) as dl:
            finnhub_ws.get_stock_price("RHM.DE", strict=True)
            finnhub_ws.get_stock_price("RHM.DE", strict=True)

        dl.assert_called_once()

    def test_get_price_for_passes_strict_only_when_asked(self):
        with patch("api.services.prices.get_stock_price", return_value=1.0) as gsp:
            prices.get_price_for(stock())
            prices.get_price_for(stock(), strict=True)

        assert gsp.call_args_list[0].args == ("AAPL",) and gsp.call_args_list[0].kwargs == {}
        assert gsp.call_args_list[1].kwargs == {"strict": True}

    def test_get_prix_passes_strict(self, test_db):
        from api.db.models import Asset

        with test_db() as s:
            asset_id = s.query(Asset).filter(Asset.symbol == "AAPL").first().id

        with patch("api.services.prices.SessionLocal", test_db), \
             patch("api.services.prices.get_stock_price", return_value=1.0) as gsp:
            prices.get_prix(asset_id, strict=True)

        assert gsp.call_args.kwargs == {"strict": True}


# ─────────────────────────────────────────────
# Prix d'hier (page d'actif, /price du bot) : la même clôture que le dashboard
# ─────────────────────────────────────────────
class TestYesterdayClose:
    def _daily(self, closes):
        import api.main as main

        day = pd.Timestamp("2024-03-05 15:30", tz="America/New_York")
        main.stock_last_bars["AAPL"] = day
        index = pd.date_range(end=day.normalize(), periods=len(closes), freq="D")

        return patch("api.services.prices.get_histories", return_value={"AAPL": pd.DataFrame({"Close": closes}, index=index)})

    def test_same_value_as_the_dashboard_percentage(self):
        import api.main as main

        with self._daily([90.0, float("nan"), 95.0, 97.0]):
            yesterday = prices.get_price_history(stock(), "1d")
            dashboard = prices.get_previous_closes(["AAPL"], main.stock_last_bars)["AAPL"]

        assert yesterday == dashboard == 95.0  # ligne vide ignorée des deux côtés

    def test_downloaded_once_per_trading_day(self):
        with self._daily([90.0, 95.0, 97.0]) as dl:
            prices.get_price_history(stock(), "1d")
            prices.get_price_history(stock(), "1d")

        dl.assert_called_once()

    def test_no_data_gives_zero(self):
        with patch("api.services.prices.get_histories", return_value={"AAPL": pd.DataFrame()}):
            assert prices.get_price_history(stock(), "1d") == 0.0

    def test_crypto_yesterday_price_still_comes_from_binance(self):
        with patch("api.services.prices.get_binance_history", return_value=[{"open": 50000.0}]) as dl, \
             patch("api.services.prices.get_histories") as yahoo:
            assert prices.get_price_history(crypto(), "1d") == 50000.0

        dl.assert_called_once()
        yahoo.assert_not_called()
