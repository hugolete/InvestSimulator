"""Reads the trading bot's decisions.log (GrokTradingBot) and formats its runs for Discord.

The functions return plain dicts ("embed specs") rather than discord.Embed objects, so they can be
tested without discord.py. bot.py turns them into embeds with to_embed().
"""
import json
import os
from datetime import date, datetime
from pathlib import Path


LOG_PATH_ENV = "DECISIONS_LOG_PATH"

# Discord embed limits
TITLE_MAX = 256
DESCRIPTION_MAX = 4096
FIELD_NAME_MAX = 256
FIELD_VALUE_MAX = 1024
FIELDS_MAX = 25
EMBED_TOTAL_MAX = 6000

COLOR_TRADES = 0x57F287
COLOR_NO_ACTION = 0x95A5A6
COLOR_DRY_RUN = 0x5865F2
COLOR_ERROR = 0xED4245
COLOR_DAY = 0xFEE75C

ACTION_ICONS = {"BUY": "🟢", "SELL": "🔴", "ORDERS": "🛡️"}
STATUS_ICONS = {"ok": "✅", "dry_run": "🧪", "error": "❌", "skipped": "⏭️"}
RUN_ERRORS = {
    "parse_error": "Unreadable model response",
    "api_error": "Gemini API error",
    "prompt_error": "Prompt preparation failed (InvestSimulator unreachable?)",
}
PHASE_LABELS = {"analyse": "Analysis", "verification": "Pre-buy check"}


class LogUnavailable(Exception):
    """decisions.log can't be read: path not configured or file missing."""


# ── reading ───────────────────────────────────────────────────────────────────

def get_log_path() -> Path:
    raw = os.getenv(LOG_PATH_ENV)

    if not raw:
        raise LogUnavailable(f"{LOG_PATH_ENV} is not set in the Discord bot's .env")

    path = Path(raw)

    if not path.is_file():
        raise LogUnavailable(f"decisions.log not found at {path}")

    return path


def read_entries(path: Path) -> list:
    """All log entries, oldest first. Unreadable lines (truncated write...) are skipped."""
    entries = []

    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()

            if not line:
                continue

            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue

            if isinstance(entry, dict):
                entries.append(entry)

    return entries


def entry_datetime(entry: dict):
    try:
        return datetime.fromisoformat(str(entry.get("timestamp", "")))
    except ValueError:
        return None


def entries_for_day(entries: list, day: date) -> list:
    """Entries logged on that day (timestamps are the bot machine's local time)."""
    result = []

    for entry in entries:
        moment = entry_datetime(entry)

        if moment and moment.date() == day:
            result.append(entry)

    return result


def last_run_day_before(entries: list, day: date) -> date | None:
    """Latest day before `day` with at least one run (on a Monday: Friday), or None."""
    days = [moment.date() for moment in map(entry_datetime, entries) if moment and moment.date() < day]

    return max(days, default=None)


# ── small formatting helpers ──────────────────────────────────────────────────

def truncate(text, limit: int) -> str:
    text = str(text or "").strip()

    if len(text) <= limit:
        return text

    return text[:limit - 1].rstrip() + "…"


def fmt_usd(value) -> str:
    try:
        return f"${float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def fmt_level(value) -> str:
    if value is None:
        return "—"

    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def fmt_time(entry: dict) -> str:
    moment = entry_datetime(entry)

    return moment.strftime("%H:%M") if moment else "??:??"


def order_label(order_type) -> str:
    return "SL" if "stop" in str(order_type).lower() else "TP"


def run_error(entry: dict):
    """(label, message) if the run failed before any trade, else None."""
    for r in entry.get("results") or []:
        status = r.get("status")

        if status in RUN_ERRORS:
            return RUN_ERRORS[status], r.get("error", "")

    return None


def trade_results(entry: dict) -> list:
    return [r for r in entry.get("results") or [] if isinstance(r.get("trade"), dict)]


def trade_label(trade: dict) -> str:
    """'BUY NVDA $4,000.00 | SL 171.50 · TP 205.00', 'SELL AMD 10.5 units', 'ORDERS PLTR: SL → 152.00, TP cancelled'."""
    action = str(trade.get("action", "?")).upper()
    symbol = trade.get("symbol", "?")

    if action == "ORDERS":
        changes = []

        for order_type, level in (trade.get("changes") or {}).items():
            changes.append(f"{order_label(order_type)} cancelled" if level is None else f"{order_label(order_type)} → {fmt_level(level)}")

        return f"ORDERS {symbol}: {', '.join(changes) or 'no change'}"

    if action == "BUY":
        label = f"BUY {symbol} {fmt_usd(trade.get('amount'))}"

        if trade.get("stop_loss") or trade.get("take_profit"):
            label += f" | SL {fmt_level(trade.get('stop_loss'))} · TP {fmt_level(trade.get('take_profit'))}"

        return label

    return f"{action} {symbol} {float(trade.get('amount') or 0):g} units"


def order_lines(orders: list) -> list:
    """One line per SL/TP order placed, replaced or cancelled after a trade."""
    lines = []

    for o in orders or []:
        icon = STATUS_ICONS.get(o.get("status"), "•")

        if not o.get("order_type"):
            lines.append(f"{icon} Orders: {o.get('error', o.get('status'))}")
            continue

        label = order_label(o.get("order_type"))

        if o.get("action") == "cancel":
            text = f"{label} {fmt_level(o.get('previous_level'))} cancelled"
        elif o.get("previous_level"):
            text = f"{label} {fmt_level(o.get('previous_level'))} → {fmt_level(o.get('level'))}"
        else:
            text = f"{label} set at {fmt_level(o.get('level'))}"

        if o.get("status") != "ok" and o.get("error"):
            text += f" ({o['error']})"

        lines.append(f"{icon} {text}")

    return lines


def tool_summary(tool_calls: list) -> str:
    """'Analysis: get_price_profile(NVDA), web_search(nvidia earnings)' – one line per phase."""
    phases = {}

    for call in tool_calls or []:
        args = call.get("args") or {}
        first_arg = truncate(next(iter(args.values()), ""), 30) if args else ""
        phases.setdefault(call.get("phase", "?"), []).append(f"{call.get('tool', '?')}({first_arg})")

    lines = [f"**{PHASE_LABELS.get(phase, phase)}:** {', '.join(calls)}" for phase, calls in phases.items()]

    return "\n".join(lines)


def run_color(entry: dict) -> int:
    if run_error(entry):
        return COLOR_ERROR

    if entry.get("dry_run"):
        return COLOR_DRY_RUN

    if any(r.get("status") == "ok" for r in trade_results(entry)):
        return COLOR_TRADES

    return COLOR_NO_ACTION


def run_oneliner(entry: dict) -> str:
    """Short summary of a run, for the daily view."""
    error = run_error(entry)

    if error:
        return f"❌ {error[0]}"

    trades = trade_results(entry)

    if not trades:
        return "💤 No action"

    parts = []

    for r in trades:
        trade = r["trade"]
        action = str(trade.get("action", "?")).upper()
        status = "" if r.get("status") == "ok" else f" {STATUS_ICONS.get(r.get('status'), r.get('status'))}"
        detail = f" {fmt_usd(trade.get('amount'))}" if action == "BUY" else ""
        parts.append(f"{ACTION_ICONS.get(action, '•')} {action} {trade.get('symbol', '?')}{detail}{status}")

    return " · ".join(parts)


def usage_text(entry: dict) -> str:
    usage = entry.get("usage") or {}
    parts = [str(entry.get("model", "?"))]

    if usage.get("api_calls"):
        parts.append(f"{usage['api_calls']} API calls")

    if usage.get("total_token_count"):
        parts.append(f"{usage['total_token_count']:,} tokens")

    if usage.get("retries"):
        parts.append(f"{usage['retries']} retries")

    if entry.get("dry_run"):
        parts.append("DRY-RUN")

    return " · ".join(parts)


# ── embeds ────────────────────────────────────────────────────────────────────

def fit_embed(spec: dict) -> dict:
    """Applies Discord's limits: truncates each part, then drops fields from the end if the total is too long."""
    spec["title"] = truncate(spec.get("title"), TITLE_MAX)
    spec["description"] = truncate(spec.get("description"), DESCRIPTION_MAX)
    spec["footer"] = truncate(spec.get("footer"), 2048)
    fields = [(truncate(name, FIELD_NAME_MAX), truncate(value, FIELD_VALUE_MAX) or "—", inline)
              for name, value, inline in spec.get("fields", [])][:FIELDS_MAX]

    def total():
        return len(spec["title"]) + len(spec["description"]) + len(spec["footer"]) + sum(len(n) + len(v) for n, v, _ in fields)

    dropped = 0

    while fields and total() > EMBED_TOTAL_MAX - 60:
        fields.pop()
        dropped += 1

    if dropped:
        fields.append(("…", f"{dropped} more section(s) hidden (Discord size limit)", False))

    spec["fields"] = fields

    return spec


def run_embed(entry: dict) -> dict:
    """Detailed view of one run: global comment, each trade with its thesis and orders, pre-buy check, tools, usage."""
    moment = entry_datetime(entry)
    when = moment.strftime("%d/%m/%Y %H:%M") if moment else "?"
    spec = {"title": f"🤖 Trading bot run — {when}", "color": run_color(entry), "fields": [], "footer": usage_text(entry)}

    error = run_error(entry)

    if error:
        spec["description"] = f"❌ **{error[0]}**\n```{truncate(error[1], 1500)}```"

        return fit_embed(spec)

    spec["description"] = truncate(entry.get("comment") or "*(no global comment)*", 1500)
    trades = trade_results(entry)

    if not trades:
        spec["fields"].append(("💤 Decision", "No action this run", False))

    for r in trades[:10]:
        trade = r["trade"]
        action = str(trade.get("action", "?")).upper()
        name = f"{STATUS_ICONS.get(r.get('status'), '•')} {ACTION_ICONS.get(action, '•')} {trade_label(trade)}"
        lines = []

        if r.get("status") == "error":
            lines.append(f"❌ {truncate(r.get('error'), 200)}")

        if trade.get("comment"):
            lines.append(f"*Thesis:* {truncate(trade['comment'], 400)}")

        if trade.get("invalidation"):
            lines.append(f"*Invalidated if:* {truncate(trade['invalidation'], 200)}")

        if trade.get("confidence") is not None:
            lines.append(f"*Confidence:* {trade['confidence']}")

        lines.extend(order_lines(r.get("orders")))
        spec["fields"].append((name, "\n".join(lines), False))

    if len(trades) > 10:
        spec["fields"].append(("…", f"{len(trades) - 10} more trade(s)", False))

    pre_check = entry.get("pre_check") or {}

    if pre_check:
        spec["fields"].append(("🔎 Pre-buy check", truncate(pre_check.get("verification") or "*(no verification text)*", 800), False))

    lessons = ((entry.get("self_critique") or {}).get("critique") or {}).get("lecons")

    if lessons:
        spec["fields"].append(("🔎 Autocritique", "\n".join(f"• {truncate(lesson, 300)}" for lesson in lessons), False))

    tools = tool_summary(entry.get("tool_calls"))

    if tools:
        spec["fields"].append((f"🛠️ Tools ({len(entry['tool_calls'])} calls)", tools, False))

    return fit_embed(spec)


def day_embed(entries: list, day: date) -> dict:
    """Summary of every run of the day: one line per run, then the day's totals."""
    lines = [f"`{fmt_time(e)}` {'🧪 ' if e.get('dry_run') else ''}{truncate(run_oneliner(e), 180)}" for e in entries]

    executed = sum(1 for e in entries for r in trade_results(e) if r.get("status") == "ok" and not e.get("dry_run"))
    errors = sum(1 for e in entries if run_error(e)) + sum(1 for e in entries for r in trade_results(e) if r.get("status") == "error")
    tokens = sum((e.get("usage") or {}).get("total_token_count") or 0 for e in entries)

    totals = f"{len(entries)} run(s) · {executed} action(s) executed · {errors} error(s) · {tokens:,} tokens"

    spec = {
        "title": f"📅 Trading bot — {day.strftime('%d/%m/%Y')}",
        "description": "\n".join(lines),
        "color": COLOR_DAY,
        "fields": [("Totals", totals, False)],
        "footer": "🧪 = dry-run · /bot_last for the details of the latest run",
    }

    return fit_embed(spec)
