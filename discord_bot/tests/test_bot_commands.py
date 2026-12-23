"""Appels API des commandes du bot (api_get mocké, interaction factice)."""
import asyncio
import sys
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bot  # noqa: E402


def make_interaction():
    interaction = MagicMock()
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    return interaction


def run_command(command, *args, **kwargs):
    """Exécute une commande slash (son callback) et renvoie l'interaction pour lire ce qui a été envoyé."""
    interaction = make_interaction()
    asyncio.run(command.callback(interaction, *args, **kwargs))

    return interaction


def route(responses):
    """api_get factice : renvoie la réponse du chemin demandé et enregistre les appels (chemin, params)."""
    calls = []

    async def fake_api_get(path, params=None):
        calls.append((path, params))
        return responses[path]

    return fake_api_get, calls


ASSETS = [
    {"symbol": "BTC", "type": "crypto", "price": 60000.0},
    {"symbol": "ETH", "type": "crypto", "price": 3000.0},
    {"symbol": "AAPL", "type": "stock", "price": 200.0},
    {"symbol": "USD", "type": "currency", "price": 0.0},
]


class TestAllPricesCommand:
    def test_uses_only_the_assets_endpoint(self):
        fake, calls = route({"/api/assets": ASSETS})

        with patch.object(bot, "api_get", fake):
            run_command(bot.allprices, "all")

        assert [path for path, _ in calls] == ["/api/assets"]

    def test_embed_groups_prices_by_type_and_hides_currency(self):
        fake, _ = route({"/api/assets": ASSETS})

        with patch.object(bot, "api_get", fake):
            interaction = run_command(bot.allprices, "all")

        embed = interaction.followup.send.call_args.kwargs["embed"]
        fields = {f.name: f.value for f in embed.fields}

        assert set(fields) == {"Crypto", "Stocks"}
        assert "**BTC**" in fields["Crypto"] and "**ETH**" in fields["Crypto"]
        assert "**AAPL**" in fields["Stocks"]

    def test_filter_keeps_one_type(self):
        fake, _ = route({"/api/assets": ASSETS})

        with patch.object(bot, "api_get", fake):
            interaction = run_command(bot.allprices, "stock")

        embed = interaction.followup.send.call_args.kwargs["embed"]

        assert [f.name for f in embed.fields] == ["Stocks"]

    def test_filter_without_match(self):
        fake, _ = route({"/api/assets": ASSETS})

        with patch.object(bot, "api_get", fake):
            interaction = run_command(bot.allprices, "etf")

        interaction.followup.send.assert_called_once_with("No prices found.")


class TestHistoryCommand:
    TRADES = [  # l'API renvoie déjà les plus récents d'abord
        {"side": "SELL", "symbol": "BTC", "quantity": 0.5, "price": 60000.0, "timestamp": "2026-12-02T10:00:00"},
        {"side": "BUY", "symbol": "BTC", "quantity": 1.0, "price": 50000.0, "timestamp": "2026-12-01T10:00:00"},
    ]

    def test_asks_the_api_for_only_the_requested_trades(self):
        fake, calls = route({"/api/profiles/3/history": self.TRADES})

        with patch.object(bot, "api_get", fake):
            run_command(bot.history, 3, 5)

        assert calls == [("/api/profiles/3/history", {"limit": 5})]

    def test_default_limit_is_10(self):
        fake, calls = route({"/api/profiles/3/history": self.TRADES})

        with patch.object(bot, "api_get", fake):
            run_command(bot.history, 3)

        assert calls[0][1] == {"limit": 10}

    def test_lines_keep_the_api_order_newest_first(self):
        fake, _ = route({"/api/profiles/3/history": self.TRADES})

        with patch.object(bot, "api_get", fake):
            interaction = run_command(bot.history, 3, 10)

        lines = interaction.followup.send.call_args.kwargs["embed"].description.split("\n")

        assert "SELL" in lines[0] and "2026-12-02" in lines[0]
        assert "BUY" in lines[1] and "2026-12-01" in lines[1]

    def test_empty_history(self):
        fake, _ = route({"/api/profiles/3/history": []})

        with patch.object(bot, "api_get", fake):
            interaction = run_command(bot.history, 3, 10)

        interaction.followup.send.assert_called_once_with("No trade history.")


class TestPriceCommand:
    def test_asks_the_api_only_for_the_displayed_periods(self):
        fake, calls = route({
            "/api/assets/BTC": {"name": "Bitcoin", "price": 60000.0, "type": "crypto"},
            "/api/prices/percentage/BTC": {"1h": 0.5, "1d": -1.0, "1w": 2.0, "1m": 10.0},
        })

        with patch.object(bot, "api_get", fake):
            run_command(bot.price, "btc")

        assert calls[1] == ("/api/prices/percentage/BTC", {"periods": "1h,1d,1w,1m"})

    def test_embed_shows_the_four_periods(self):
        fake, _ = route({
            "/api/assets/BTC": {"name": "Bitcoin", "price": 60000.0, "type": "crypto"},
            "/api/prices/percentage/BTC": {"1h": 0.5, "1d": -1.0, "1w": 2.0, "1m": 10.0},
        })

        with patch.object(bot, "api_get", fake):
            interaction = run_command(bot.price, "btc")

        embed = interaction.followup.send.call_args.kwargs["embed"]

        assert [f.name for f in embed.fields] == ["Price", "Type", "1H", "1D", "1W", "1M"]


def make_run(timestamp):
    return {"timestamp": timestamp, "model": "gemini", "dry_run": False, "comment": "Rien à faire.", "results": []}


class TestTradingBotCommands:
    THURSDAY = make_run("2026-12-17T20:45:00")
    FRIDAY = [make_run("2026-12-18T14:45:00"), make_run("2026-12-18T20:45:00")]
    MONDAY = make_run("2026-12-21T14:45:00")

    def run_on_monday(self, command, entries, **kwargs):
        """Exécute la commande un lundi (21/12/2026) avec ces runs dans le log ; renvoie les messages envoyés."""
        with patch.object(bot, "load_runs", AsyncMock(return_value=entries)), patch.object(bot, "date") as fake_date:
            fake_date.today.return_value = date(2026, 12, 21)
            interaction = run_command(command, **kwargs)

        return interaction.followup.send.call_args_list

    def test_last_shows_the_latest_run_of_a_previous_day(self):
        sent = self.run_on_monday(bot.bot_last, [self.THURSDAY, *self.FRIDAY])

        assert len(sent) == 1
        assert "18/12/2026 20:45" in sent[0].kwargs["embed"].title

    def test_last_with_an_empty_log(self):
        sent = self.run_on_monday(bot.bot_last, [])

        assert "no logged run" in sent[0].args[0]

    def test_yesterday_on_a_monday_shows_friday(self):
        sent = self.run_on_monday(bot.bot_yesterday, [self.THURSDAY, *self.FRIDAY, self.MONDAY])

        assert len(sent) == 1
        assert "18/12/2026" in sent[0].kwargs["embed"].title
        assert len(sent[0].kwargs["embed"].description.split("\n")) == 2

    def test_yesterday_details_adds_one_message_per_run(self):
        sent = self.run_on_monday(bot.bot_yesterday, [self.THURSDAY, *self.FRIDAY], details=True)

        assert [s.kwargs["embed"].title[-5:] for s in sent[1:]] == ["14:45", "20:45"]

    def test_yesterday_without_previous_run(self):
        sent = self.run_on_monday(bot.bot_yesterday, [self.MONDAY])

        assert "no logged run before today" in sent[0].args[0]

    def test_today_shows_only_today(self):
        sent = self.run_on_monday(bot.bot_today, [*self.FRIDAY, self.MONDAY], details=True)

        assert len(sent) == 2
        assert "21/12/2026" in sent[0].kwargs["embed"].title

    def test_today_without_run_points_to_the_other_commands(self):
        sent = self.run_on_monday(bot.bot_today, self.FRIDAY)

        assert "18/12/2026 20:45" in sent[0].args[0] and "/bot_yesterday" in sent[0].args[0]
