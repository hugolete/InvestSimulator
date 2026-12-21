"""Tests for bot_log.py: reading decisions.log and formatting the trading bot's runs for Discord."""
import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bot_log  # noqa: E402
from bot_log import (  # noqa: E402
    LogUnavailable, get_log_path, read_entries, entries_for_day, trade_label, order_lines, run_oneliner,
    run_embed, day_embed, fit_embed, tool_summary, COLOR_TRADES, COLOR_ERROR, COLOR_DRY_RUN, COLOR_NO_ACTION,
    EMBED_TOTAL_MAX, FIELD_VALUE_MAX,
)


# Entries shaped like trade_executor.log_decision's output
BUY_RUN = {
    "timestamp": "2026-12-18T10:30:12.123456",
    "model": "gemini-3.5-flash-lite",
    "dry_run": False,
    "comment": "Rebond tech, NVDA sous-pondéré.",
    "tool_calls": [
        {"phase": "analyse", "round": 1, "tool": "get_price_profile", "args": {"ticker": "NVDA"}, "result": {}},
        {"phase": "analyse", "round": 2, "tool": "web_search", "args": {"query": "nvidia earnings guidance", "max_results": 3}, "result": []},
        {"phase": "verification", "round": 1, "tool": "get_current_price", "args": {"ticker": "NVDA"}, "result": 182.1},
    ],
    "pre_check": {"initial_response": "{}", "check_message": "...", "hit_rates": {}, "verification": "SL à -6% atteint 20% du temps, je confirme."},
    "usage": {"api_calls": 4, "retries": 0, "total_token_count": 18250},
    "raw_response": "{}",
    "results": [
        {
            "trade": {"action": "BUY", "symbol": "NVDA", "amount": 4000.0, "comment": "Thèse NVDA", "confidence": 0.7,
                      "invalidation": "Clôture sous 170", "stop_loss": 171.5, "take_profit": 205.0},
            "status": "ok",
            "response": {},
            "orders": [
                {"order_type": "stop-loss", "level": 171.5, "percentage": 5.8, "quantity": 21.9, "status": "ok", "response": {}},
                {"order_type": "take-profit", "level": 205.0, "status": "error", "error": "HTTP 500"},
            ],
        },
        {
            "trade": {"action": "ORDERS", "symbol": "PLTR", "comment": "Remonte le stop", "changes": {"stop-loss": 152.0, "take-profit": None}},
            "status": "ok",
            "orders": [
                {"order_type": "stop-loss", "level": 152.0, "previous_level": 140.0, "status": "ok"},
                {"order_type": "take-profit", "level": None, "action": "cancel", "order_id": 9, "previous_level": 190.0, "status": "ok"},
            ],
        },
    ],
}

NO_ACTION_RUN = {"timestamp": "2026-12-18T15:00:00", "model": "gemini-3.5-flash-lite", "dry_run": False, "comment": "Rien à faire.",
                 "tool_calls": [], "pre_check": None, "usage": {"api_calls": 1, "total_token_count": 9000}, "raw_response": "{}", "results": []}

ERROR_RUN = {"timestamp": "2026-12-18T18:00:00", "model": "gemini-3.5-flash-lite", "dry_run": False, "comment": "", "tool_calls": [],
             "pre_check": None, "usage": None, "raw_response": None, "results": [{"status": "api_error", "error": "503 UNAVAILABLE"}]}

YESTERDAY_RUN = {**NO_ACTION_RUN, "timestamp": "2026-12-17T22:00:00"}

TODAY = date(2026, 12, 18)


def embed_size(spec: dict) -> int:
    return len(spec["title"]) + len(spec["description"]) + len(spec["footer"]) + sum(len(n) + len(v) for n, v, _ in spec["fields"])


@pytest.fixture
def log_file(tmp_path):
    path = tmp_path / "decisions.log"
    lines = [json.dumps(e, ensure_ascii=False) for e in (YESTERDAY_RUN, BUY_RUN, NO_ACTION_RUN)]
    path.write_text("\n".join(lines) + "\n{truncated line\n\n", encoding="utf-8")

    return path


class TestReading:
    def test_read_entries_skips_unreadable_lines(self, log_file):
        entries = read_entries(log_file)

        assert [e["timestamp"] for e in entries] == [YESTERDAY_RUN["timestamp"], BUY_RUN["timestamp"], NO_ACTION_RUN["timestamp"]]

    def test_entries_for_day_keeps_only_that_day(self, log_file):
        today = entries_for_day(read_entries(log_file), TODAY)

        assert [e["timestamp"][:10] for e in today] == ["2026-12-18", "2026-12-18"]

    def test_entries_without_valid_timestamp_are_ignored(self):
        assert entries_for_day([{"timestamp": "not a date"}, {}], TODAY) == []

    def test_log_path_not_configured(self, monkeypatch):
        monkeypatch.delenv(bot_log.LOG_PATH_ENV, raising=False)

        with pytest.raises(LogUnavailable, match="not set"):
            get_log_path()

    def test_log_path_missing_file(self, monkeypatch, tmp_path):
        monkeypatch.setenv(bot_log.LOG_PATH_ENV, str(tmp_path / "missing.log"))

        with pytest.raises(LogUnavailable, match="not found"):
            get_log_path()

    def test_log_path_ok(self, monkeypatch, log_file):
        monkeypatch.setenv(bot_log.LOG_PATH_ENV, str(log_file))

        assert get_log_path() == log_file


class TestLabels:
    def test_buy_label_with_levels(self):
        assert trade_label(BUY_RUN["results"][0]["trade"]) == "BUY NVDA $4,000.00 | SL 171.50 · TP 205.00"

    def test_sell_label(self):
        assert trade_label({"action": "SELL", "symbol": "AMD", "amount": 10.5}) == "SELL AMD 10.5 units"

    def test_orders_label(self):
        assert trade_label(BUY_RUN["results"][1]["trade"]) == "ORDERS PLTR: SL → 152.00, TP cancelled"

    def test_order_lines(self):
        assert order_lines(BUY_RUN["results"][0]["orders"]) == ["✅ SL set at 171.50", "❌ TP set at 205.00 (HTTP 500)"]
        assert order_lines(BUY_RUN["results"][1]["orders"]) == ["✅ SL 140.00 → 152.00", "✅ TP 190.00 cancelled"]

    def test_order_lines_global_error(self):
        assert order_lines([{"status": "error", "error": "Prix indisponible"}]) == ["❌ Orders: Prix indisponible"]

    def test_tool_summary_groups_by_phase(self):
        assert tool_summary(BUY_RUN["tool_calls"]) == (
            "**Analysis:** get_price_profile(NVDA), web_search(nvidia earnings guidance)\n"
            "**Pre-buy check:** get_current_price(NVDA)"
        )

    def test_oneliners(self):
        assert run_oneliner(BUY_RUN) == "🟢 BUY NVDA $4,000.00 · 🛡️ ORDERS PLTR"
        assert run_oneliner(NO_ACTION_RUN) == "💤 No action"
        assert run_oneliner(ERROR_RUN) == "❌ Gemini API error"

    def test_oneliner_marks_failed_and_dry_run_trades(self):
        entry = {"results": [{"trade": {"action": "SELL", "symbol": "AMD", "amount": 3}, "status": "error", "error": "x"},
                             {"trade": {"action": "BUY", "symbol": "SPY", "amount": 500}, "status": "dry_run"}]}

        assert run_oneliner(entry) == "🔴 SELL AMD ❌ · 🟢 BUY SPY $500.00 🧪"


class TestRunEmbed:
    def test_trades_run(self):
        spec = run_embed(BUY_RUN)
        names = [name for name, _, _ in spec["fields"]]
        buy_value = spec["fields"][0][1]

        assert spec["title"] == "🤖 Trading bot run — 18/12/2026 10:30"
        assert spec["color"] == COLOR_TRADES
        assert spec["description"] == "Rebond tech, NVDA sous-pondéré."
        assert names[0] == "✅ 🟢 BUY NVDA $4,000.00 | SL 171.50 · TP 205.00"
        assert "*Thesis:* Thèse NVDA" in buy_value and "*Invalidated if:* Clôture sous 170" in buy_value
        assert "❌ TP set at 205.00 (HTTP 500)" in buy_value
        assert names[2:] == ["🔎 Pre-buy check", "🛠️ Tools (3 calls)"]
        assert spec["footer"] == "gemini-3.5-flash-lite · 4 API calls · 18,250 tokens"

    def test_self_critique_lessons_come_before_tools(self):
        entry = {**BUY_RUN, "self_critique": {"action_count": 5, "critique": {"lecons": ["Attendre les résultats", "Stop plus large"]}}}
        fields = run_embed(entry)["fields"]

        assert [name for name, _, _ in fields][-2:] == ["🔎 Autocritique", "🛠️ Tools (3 calls)"]
        assert fields[-2][1] == "• Attendre les résultats\n• Stop plus large"

    def test_no_action_run(self):
        spec = run_embed(NO_ACTION_RUN)

        assert spec["color"] == COLOR_NO_ACTION
        assert spec["fields"] == [("💤 Decision", "No action this run", False)]

    def test_error_run(self):
        spec = run_embed(ERROR_RUN)

        assert spec["color"] == COLOR_ERROR
        assert "Gemini API error" in spec["description"] and "503 UNAVAILABLE" in spec["description"]
        assert spec["fields"] == []

    def test_dry_run(self):
        spec = run_embed({**BUY_RUN, "dry_run": True})

        assert spec["color"] == COLOR_DRY_RUN
        assert spec["footer"].endswith("DRY-RUN")

    def test_huge_run_fits_discord_limits(self):
        trade = {"action": "BUY", "symbol": "X", "amount": 1, "comment": "a" * 3000, "invalidation": "b" * 3000}
        entry = {**BUY_RUN, "comment": "c" * 9000, "results": [{"trade": trade, "status": "ok"}] * 15}
        spec = run_embed(entry)

        assert embed_size(spec) <= EMBED_TOTAL_MAX
        assert all(len(value) <= FIELD_VALUE_MAX for _, value, _ in spec["fields"])
        assert spec["fields"][-1][0] == "…"


class TestDayEmbed:
    def test_day_summary(self):
        spec = day_embed([BUY_RUN, NO_ACTION_RUN, ERROR_RUN], TODAY)

        assert spec["title"] == "📅 Trading bot — 18/12/2026"
        assert spec["description"].splitlines() == [
            "`10:30` 🟢 BUY NVDA $4,000.00 · 🛡️ ORDERS PLTR",
            "`15:00` 💤 No action",
            "`18:00` ❌ Gemini API error",
        ]
        assert spec["fields"] == [("Totals", "3 run(s) · 2 action(s) executed · 1 error(s) · 27,250 tokens", False)]

    def test_dry_run_actions_not_counted_as_executed(self):
        spec = day_embed([{**BUY_RUN, "dry_run": True}], TODAY)

        assert spec["description"].startswith("`10:30` 🧪 ")
        assert "0 action(s) executed" in spec["fields"][0][1]


def test_fit_embed_truncates_parts():
    spec = fit_embed({"title": "t" * 300, "description": "", "footer": "", "fields": [("n", "", True)]})

    assert len(spec["title"]) == 256 and spec["title"].endswith("…")
    assert spec["fields"] == [("n", "—", True)]
