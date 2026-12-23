import asyncio
import os
from datetime import date
import discord
from discord.ext import commands
from discord import app_commands
import aiohttp
from dotenv import load_dotenv
from bot_log import (
    LogUnavailable, get_log_path, read_entries, entries_for_day, last_run_day_before, run_embed, day_embed, entry_datetime,
)
from tax_format import format_taxes_embed, format_settle_preview, format_settle_result, portfolio_tax_fields, fmt_eur

load_dotenv()

API_BASE = os.getenv("API_BASE_URL", "http://localhost:8000")
TOKEN = os.getenv("DISCORD_TOKEN")
API_KEY = os.getenv("API_SECRET_KEY")


intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)


# ── helpers ──────────────────────────────────────────────────────────────────

class APIError(Exception):
    """Erreur renvoyée par l'API, avec le message 'detail' de FastAPI."""

    def __init__(self, message, status=None, detail=None):
        super().__init__(message)
        self.status = status
        self.detail = detail  # detail brut (str, liste ou dict, ex. 409 du règlement des taxes)


def format_api_detail(detail):
    # HTTPException -> string ; erreur 422 -> liste [{loc: [..., "champ"], msg: "..."}]
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list):
        parts = []
        for d in detail:
            if not isinstance(d, dict):
                continue
            loc = d.get("loc") or []
            field = loc[-1] if loc else None
            parts.append(f"{field} : {d.get('msg')}" if field else str(d.get("msg")))
        return " ; ".join(parts) or None
    return None


async def _read_response(r: aiohttp.ClientResponse):
    if r.status >= 400:
        raw = None

        try:
            body = await r.json(content_type=None)
            raw = body.get("detail") if isinstance(body, dict) else None
            detail = format_api_detail(raw)
        except Exception:
            detail = None

        if detail is None and isinstance(raw, dict):
            detail = raw.get("message")

        raise APIError(detail or f"HTTP {r.status}", status=r.status, detail=raw)
    return await r.json()


async def _api_request(method: str, path: str, data: dict | None = None, params: dict | None = None,
                       json: dict | None = None):
    # data   -> corps du formulaire (endpoints avec Form(...) : /api/buy, /api/sell)
    # params -> paramètres d'URL (endpoints avec paramètres simples : /api/profiles?name=...)
    # json   -> corps JSON (endpoints avec un modèle : /api/profiles/{id}/taxes/settle)
    async with aiohttp.ClientSession() as s:
        async with s.request(method, f"{API_BASE}{path}", data=data, params=params, json=json,
                             headers={"X-API-Key": API_KEY}) as r:
            return await _read_response(r)


async def api_get(path: str, params: dict | None = None):
    return await _api_request("GET", path, params=params)


async def api_post(path: str, data: dict | None = None, params: dict | None = None):
    return await _api_request("POST", path, data=data, params=params)


async def api_post_json(path: str, body: dict):
    return await _api_request("POST", path, json=body)


async def api_delete(path: str):
    return await _api_request("DELETE", path)


def fmt_price(p) -> str:
    if p is None:
        return "N/A"
    try:
        f = float(p)
        return f"${f:,.2f}" if f >= 1 else f"${f:.6f}"
    except (TypeError, ValueError):
        return str(p)


def pct_emoji(v) -> str:
    try:
        return "🟢" if float(v) >= 0 else "🔴"
    except (TypeError, ValueError):
        return "⚪"


# ── events ───────────────────────────────────────────────────────────────────

@bot.event
async def on_ready():
    await bot.tree.sync()
    print(f"Logged in as {bot.user} — slash commands synced")


# ── /profiles ────────────────────────────────────────────────────────────────

@bot.tree.command(name="profiles", description="List all InvestSimulator profiles")
async def profiles(interaction: discord.Interaction):
    await interaction.response.defer()
    try:
        data = await api_get("/api/profiles")
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    if not data:
        await interaction.followup.send("No profiles found.")
        return

    lines = [f"**ID {p['id']}** — {p['name']}" for p in data]
    embed = discord.Embed(title="📋 Profiles", description="\n".join(lines), color=0x5865F2)
    await interaction.followup.send(embed=embed)


@bot.tree.command(name="create_profile", description="Create a new InvestSimulator profile")
@app_commands.describe(name="Profile name")
async def create_profile(interaction: discord.Interaction, name: str):
    await interaction.response.defer()
    try:
        data = await api_post("/api/profiles", params={"name": name})
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return
    embed = discord.Embed(
        title="✅ Profile created",
        description=f"**{data.get('name', name)}** — ID `{data.get('id')}`\nStarting balance: **$2,000 USD**",
        color=0x57F287,
    )
    await interaction.followup.send(embed=embed)


# ── /portfolio ────────────────────────────────────────────────────────────────

@bot.tree.command(name="portfolio", description="Show a profile's portfolio summary")
@app_commands.describe(user_id="Profile ID")
async def portfolio(interaction: discord.Interaction, user_id: int):
    await interaction.response.defer()
    try:
        data = await api_get(f"/api/profiles/{user_id}")
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    assets = data.get("assets", [])
    total = data.get("total_worth", 0)
    perf = data.get("performance", {})

    embed = discord.Embed(title=f"💼 Portfolio — {data.get('profileName', user_id)}", color=0x5865F2)
    embed.add_field(name="Total worth", value=fmt_price(total), inline=True)

    # performance is a plain float (% vs $2000 baseline), not a dict
    perf_pct = perf if not isinstance(perf, dict) else None
    embed.add_field(
        name="Performance",
        value=f"{pct_emoji(perf_pct)} {float(perf_pct):+.2f}%" if perf_pct is not None else "N/A",
        inline=True,
    )

    cash_assets = [a for a in assets if a.get("type") == "fiat"]
    other_assets = [a for a in assets if a.get("type") != "fiat"]

    if cash_assets:
        cash_total = sum(float(a.get("worth", 0)) for a in cash_assets)
        embed.add_field(name="Cash", value=fmt_price(cash_total), inline=True)

    if other_assets:
        lines = []
        for a in other_assets[:10]:
            symbol = a.get("symbol", "?")
            qty = float(a.get("quantity", 0))
            val = float(a.get("worth", 0))
            lines.append(f"**{symbol}** × {qty:g} = {fmt_price(val)}")
        embed.add_field(name="Holdings", value="\n".join(lines) or "None", inline=False)

    for f in portfolio_tax_fields(data):
        embed.add_field(name=f["name"], value=f["value"], inline=f["inline"])

    await interaction.followup.send(embed=embed)


# ── /positions ────────────────────────────────────────────────────────────────

@bot.tree.command(name="positions", description="Show open positions with P&L")
@app_commands.describe(user_id="Profile ID")
async def positions(interaction: discord.Interaction, user_id: int):
    await interaction.response.defer()
    try:
        data = await api_get(f"/api/profiles/{user_id}/positions")
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    if not data:
        await interaction.followup.send("No open positions.")
        return

    embed = discord.Embed(title=f"📊 Positions — profile {user_id}", color=0x5865F2)
    for pos in data[:15]:
        symbol = pos.get("symbol", "?")
        qty = pos.get("quantity", 0)
        pmp = pos.get("pmp", 0)
        current = pos.get("current_price", 0)
        gain = pos.get("pnl_percent", 0)
        value = pos.get("current_value", 0)
        embed.add_field(
            name=f"{pct_emoji(gain)} {symbol}",
            value=(
                f"Qty: `{float(qty):g}`\n"
                f"Avg: {fmt_price(pmp)} → {fmt_price(current)}\n"
                f"P&L: **{float(gain):+.2f}%** ({fmt_price(value)})"
            ),
            inline=True,
        )
    await interaction.followup.send(embed=embed)


# ── /price ────────────────────────────────────────────────────────────────────

PRICE_PERIODS = ["1h", "1d", "1w", "1m"]  # variations affichées (et seules demandées à l'API)

@bot.tree.command(name="price", description="Get the current price of an asset")
@app_commands.describe(symbol="Asset symbol, e.g. BTC, AAPL")
async def price(interaction: discord.Interaction, symbol: str):
    await interaction.response.defer()
    try:
        data = await api_get(f"/api/assets/{symbol.upper()}")
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    try:
        # Seules les périodes affichées sont demandées (4 téléchargements au lieu de 8)
        pct_data = await api_get(f"/api/prices/percentage/{symbol.upper()}", params={"periods": ",".join(PRICE_PERIODS)})
    except Exception:
        pct_data = {}

    embed = discord.Embed(
        title=f"💰 {data.get('name', symbol.upper())} ({symbol.upper()})",
        color=0xFEE75C,
    )
    embed.add_field(name="Price", value=fmt_price(data.get("price")), inline=True)
    embed.add_field(name="Type", value=data.get("type", "?").capitalize(), inline=True)

    for period in PRICE_PERIODS:
        val = pct_data.get(period)
        if val is not None:
            embed.add_field(
                name=period.upper(),
                value=f"{pct_emoji(val)} {float(val):+.2f}%",
                inline=True,
            )

    await interaction.followup.send(embed=embed)


# ── /buy ──────────────────────────────────────────────────────────────────────

@bot.tree.command(name="buy", description="Buy an asset")
@app_commands.describe(
    user_id="Profile ID",
    symbol="Asset symbol, e.g. BTC, AAPL",
    amount="Amount in USD to spend",
    comment="Optional trade comment",
)
async def buy(interaction: discord.Interaction, user_id: int, symbol: str, amount: app_commands.Range[float, 0.01, None], comment: str = ""):
    await interaction.response.defer()
    try:
        data = await api_post(
            "/api/buy",
            {
                "user_id": str(user_id),
                "symbol": symbol.upper(),
                "amount_fiat": str(amount),
                "comment": comment,
                "currency": "USD",
            },
        )
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    embed = discord.Embed(title=f"✅ Buy executed — {symbol.upper()}", color=0x57F287)
    embed.add_field(name="Spent", value=fmt_price(amount), inline=True)
    # API returns "amount" (qty received) and "assetUnitPrice" as strings like "150.0$"
    qty = data.get("amount")
    if qty is not None:
        embed.add_field(name="Quantity", value=f"{float(qty):g}", inline=True)
    px = data.get("assetUnitPrice")
    if px is not None:
        embed.add_field(name="Unit price", value=str(px), inline=True)
    if comment:
        embed.add_field(name="Comment", value=comment, inline=False)
    await interaction.followup.send(embed=embed)


# ── /sell ─────────────────────────────────────────────────────────────────────

@bot.tree.command(name="sell", description="Sell an asset")
@app_commands.describe(
    user_id="Profile ID",
    symbol="Asset symbol, e.g. BTC, AAPL",
    quantity="Quantity of the asset to sell",
    comment="Optional trade comment",
)
async def sell(interaction: discord.Interaction, user_id: int, symbol: str, quantity: app_commands.Range[float, 0.00000001, None], comment: str = ""):
    await interaction.response.defer()
    try:
        data = await api_post(
            "/api/sell",
            {
                "user_id": str(user_id),
                "symbol": symbol.upper(),
                "asset_amount": str(quantity),
                "comment": comment,
                "currency": "USD",
            },
        )
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    embed = discord.Embed(title=f"✅ Sell executed — {symbol.upper()}", color=0xED4245)
    embed.add_field(name="Quantity sold", value=f"{quantity:g}", inline=True)
    # API returns "total_price" and "price" as strings like "1500.0$"
    received = data.get("total_price")
    if received is not None:
        embed.add_field(name="Received", value=str(received), inline=True)
    px = data.get("price")
    if px is not None:
        embed.add_field(name="Unit price", value=str(px), inline=True)
    if comment:
        embed.add_field(name="Comment", value=comment, inline=False)
    await interaction.followup.send(embed=embed)


# ── /history ──────────────────────────────────────────────────────────────────

@bot.tree.command(name="history", description="Show trade history for a profile")
@app_commands.describe(user_id="Profile ID", limit="Max trades to display (default 10)")
async def history(interaction: discord.Interaction, user_id: int, limit: app_commands.Range[int, 1, 50] = 10):
    await interaction.response.defer()
    try:
        # L'API ne renvoie que les `limit` derniers trades, du plus récent au plus ancien (pas tout l'historique)
        recent = await api_get(f"/api/profiles/{user_id}/history", params={"limit": limit})
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    if not recent:
        await interaction.followup.send("No trade history.")
        return

    lines = []
    for t in recent:
        side = t.get("side", "?")
        symbol = t.get("symbol", "?")
        qty = t.get("quantity", 0)
        px = t.get("price", 0)
        ts = t.get("timestamp", "")[:10]
        icon = "🟢" if side == "BUY" else "🔴"
        lines.append(f"{icon} **{side}** {symbol} × {float(qty):g} @ {fmt_price(px)} `{ts}`")

    embed = discord.Embed(
        title=f"📜 Trade history — profile {user_id}",
        description="\n".join(lines),
        color=0x5865F2,
    )
    await interaction.followup.send(embed=embed)


# ── /cash ─────────────────────────────────────────────────────────────────────

@bot.tree.command(name="cash", description="Show available cash for a profile")
@app_commands.describe(user_id="Profile ID")
async def cash(interaction: discord.Interaction, user_id: int):
    await interaction.response.defer()
    try:
        data = await api_get(f"/api/profiles/{user_id}/cash")
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    amount = data if not isinstance(data, dict) else (data.get("cash") or data.get("usd") or data.get("balance"))
    await interaction.followup.send(f"💵 Available cash for profile `{user_id}`: **{fmt_price(amount)}**")


# ── /orders ───────────────────────────────────────────────────────────────────

@bot.tree.command(name="orders", description="List active stop-loss / take-profit orders")
@app_commands.describe(user_id="Profile ID")
async def orders(interaction: discord.Interaction, user_id: int):
    await interaction.response.defer()
    try:
        data = await api_get(f"/api/profiles/{user_id}/orders")
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    if not data:
        await interaction.followup.send("No active orders.")
        return

    embed = discord.Embed(title=f"🔔 Orders — profile {user_id}", color=0xFEE75C)
    embed.set_footer(text="Use /cancel_order with the order ID (#) to cancel an order")
    for o in data:
        order_id = o.get("id", "?")
        symbol = o.get("symbol", "?")
        otype = o.get("type", "?")
        pct = o.get("target_perc", 0)
        trigger = o.get("trigger_price", 0)
        qty = o.get("quantity", 0)
        icon = "🛑" if otype == "STOP_LOSS" else "🎯"
        embed.add_field(
            name=f"{icon} #{order_id} {otype} — {symbol}",
            value=f"Trigger: {fmt_price(trigger)} ({float(pct):+.1f}%)\nQty: {float(qty):g}",
            inline=True,
        )
    await interaction.followup.send(embed=embed)


# ── /cancel_order ─────────────────────────────────────────────────────────────

@bot.tree.command(name="cancel_order", description="Cancel a stop-loss / take-profit order")
@app_commands.describe(user_id="Profile ID", order_id="Order ID (shown as #id in /orders)")
async def cancel_order(interaction: discord.Interaction, user_id: int, order_id: int):
    await interaction.response.defer()
    try:
        data = await api_delete(f"/api/profiles/{user_id}/orders/{order_id}")
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return
    await interaction.followup.send(f"🗑️ {data.get('message', f'Order #{order_id} cancelled')} (profile `{user_id}`).")


# ── /set_order ────────────────────────────────────────────────────────────────

@bot.tree.command(name="set_order", description="Create or update a stop-loss / take-profit order")
@app_commands.describe(
    user_id="Profile ID",
    symbol="Asset symbol",
    order_type="STOP_LOSS or TAKE_PROFIT",
    percentage="Trigger % (negative for stop-loss, positive for take-profit)",
    quantity="Quantity to sell when triggered",
)
@app_commands.choices(order_type=[
    app_commands.Choice(name="Stop Loss", value="STOP_LOSS"),
    app_commands.Choice(name="Take Profit", value="TAKE_PROFIT"),
])
async def set_order(
    interaction: discord.Interaction,
    user_id: int,
    symbol: str,
    order_type: str,
    percentage: float,
    quantity: app_commands.Range[float, 0.00000001, None],
):
    await interaction.response.defer()
    try:
        # endpoint uses query params, not form data
        data = await api_post(
            f"/api/profiles/{user_id}/orders",
            params={
                "symbol": symbol.upper(),
                "order_type": order_type,
                "percentage": str(percentage),
                "quantity": str(quantity),
            },
        )
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    icon = "🛑" if order_type == "STOP_LOSS" else "🎯"
    # response: {"status": "success", "message": "stop-loss configuré à 150.00 (-5.0%)"}
    msg = data.get("message", "")
    embed = discord.Embed(
        title=f"{icon} Order set — {symbol.upper()}",
        description=f"Type: **{order_type}**\nQty: {quantity:g}\n{msg}",
        color=0x57F287,
    )
    await interaction.followup.send(embed=embed)


# ── /allprices ────────────────────────────────────────────────────────────────

@bot.tree.command(name="allprices", description="Show current prices for all assets")
@app_commands.describe(filter="Filter by type: crypto, stock, etf, currency, commodity")
@app_commands.choices(filter=[
    app_commands.Choice(name="All", value="all"),
    app_commands.Choice(name="Crypto", value="crypto"),
    app_commands.Choice(name="Stocks", value="stock"),
    app_commands.Choice(name="ETFs", value="etf"),
    app_commands.Choice(name="Currency", value="currency"),
])
async def allprices(interaction: discord.Interaction, filter: str = "all"):
    await interaction.response.defer()
    try:
        # /api/assets contient déjà symbole, type et prix : inutile d'appeler aussi /api/allprices (mêmes prix)
        assets = await api_get("/api/assets")
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    prices = {a["symbol"]: a["price"] for a in assets}
    type_map = {a["symbol"]: a["type"] for a in assets}

    if filter != "all":
        prices = {s: p for s, p in prices.items() if type_map.get(s) == filter}

    if not prices:
        await interaction.followup.send("No prices found.")
        return

    # group by type for display
    groups: dict[str, list[str]] = {}
    for symbol, p in sorted(prices.items()):
        t = type_map.get(symbol, "other")
        if filter == "all" and t in ("currency",):
            continue  # skip fiat clutter in "all" view
        line = f"**{symbol}** {fmt_price(p)}"
        groups.setdefault(t, []).append(line)

    type_labels = {"crypto": "Crypto", "stock": "Stocks", "etf": "ETFs", "currency": "Currency", "commodity": "Commodity"}
    embed = discord.Embed(title="💹 All prices", color=0x5865F2)

    for t, lines in groups.items():
        label = type_labels.get(t, t.capitalize())
        # split into chunks of 20 to stay within Discord field limits
        for i in range(0, len(lines), 20):
            chunk = lines[i:i + 20]
            embed.add_field(name=label if i == 0 else f"{label} (cont.)", value="\n".join(chunk), inline=True)
            if len(embed.fields) >= 24:
                break
        if len(embed.fields) >= 24:
            break

    await interaction.followup.send(embed=embed)


# ── /market ───────────────────────────────────────────────────────────────────

@bot.tree.command(name="market", description="Show daily performance for all assets")
async def market(interaction: discord.Interaction):
    await interaction.response.defer()
    try:
        data = await api_get("/api/performances")
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    if not data:
        await interaction.followup.send("No performance data available.")
        return

    # API returns a list of {"symbol": ..., "percentage": ...} dicts
    items = sorted(data, key=lambda x: float(x.get("percentage") or 0), reverse=True)
    top = items[:8]
    bottom = items[-5:]

    embed = discord.Embed(title="📈 Market — daily performance", color=0x5865F2)

    top_lines = [f"{pct_emoji(x['percentage'])} **{x['symbol']}** {float(x['percentage']):+.2f}%" for x in top]
    embed.add_field(name="Top gainers", value="\n".join(top_lines), inline=True)

    bottom_lines = [f"{pct_emoji(x['percentage'])} **{x['symbol']}** {float(x['percentage']):+.2f}%" for x in bottom]
    embed.add_field(name="Top losers", value="\n".join(bottom_lines), inline=True)

    await interaction.followup.send(embed=embed)


# ── /favorites ────────────────────────────────────────────────────────────────

@bot.tree.command(name="favorites", description="List favorite assets for a profile")
@app_commands.describe(user_id="Profile ID")
async def favorites(interaction: discord.Interaction, user_id: int):
    await interaction.response.defer()
    try:
        data = await api_get(f"/api/favorites/{user_id}")
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    symbols = data if isinstance(data, list) else data.get("favorites", [])
    if not symbols:
        await interaction.followup.send("No favorites set.")
        return

    await interaction.followup.send(f"⭐ Favorites for profile `{user_id}`: " + ", ".join(f"**{s}**" for s in symbols))


@bot.tree.command(name="add_favorite", description="Add an asset to favorites")
@app_commands.describe(user_id="Profile ID", symbol="Asset symbol")
async def add_favorite(interaction: discord.Interaction, user_id: int, symbol: str):
    await interaction.response.defer()
    try:
        await api_post(f"/api/favorites/{user_id}", params={"symbol": symbol.upper()})
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return
    await interaction.followup.send(f"⭐ **{symbol.upper()}** added to favorites for profile `{user_id}`.")


@bot.tree.command(name="remove_favorite", description="Remove an asset from favorites")
@app_commands.describe(user_id="Profile ID", symbol="Asset symbol")
async def remove_favorite(interaction: discord.Interaction, user_id: int, symbol: str):
    await interaction.response.defer()
    try:
        await api_delete(f"/api/favorites/{user_id}/{symbol.upper()}")
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return
    await interaction.followup.send(f"🗑️ **{symbol.upper()}** removed from favorites for profile `{user_id}`.")


# ── /bot_last, /bot_today, /bot_yesterday (decisions.log of the trading bot) ──

def to_embed(spec: dict) -> discord.Embed:
    embed = discord.Embed(title=spec["title"], description=spec["description"], color=spec["color"])

    for name, value, inline in spec["fields"]:
        embed.add_field(name=name, value=value, inline=inline)

    if spec.get("footer"):
        embed.set_footer(text=spec["footer"])

    return embed


async def load_runs() -> list:
    """Every run in the log, oldest first. Reads the file in a thread so the bot isn't blocked."""
    return await asyncio.to_thread(read_entries, get_log_path())


def no_run_today_message(entries: list) -> str:
    message = "💤 The trading bot hasn't run today."
    last = entry_datetime(entries[-1]) if entries else None

    if last:
        message += f" Last run: **{last.strftime('%d/%m/%Y %H:%M')}** (see /bot_last or /bot_yesterday)."

    return message


async def send_day(interaction: discord.Interaction, entries: list, day: date, details: bool):
    """Summary of the day's runs, then each run in full if details is set."""
    runs = entries_for_day(entries, day)
    await interaction.followup.send(embed=to_embed(day_embed(runs, day)))

    # Discord caps a message at 6000 characters of embeds: one message per run
    if details:
        for entry in runs:
            await interaction.followup.send(embed=to_embed(run_embed(entry)))


@bot.tree.command(name="bot_last", description="Details of the trading bot's latest run, whatever its day")
async def bot_last(interaction: discord.Interaction):
    await interaction.response.defer()

    try:
        entries = await load_runs()
    except (LogUnavailable, OSError) as e:
        await interaction.followup.send(f"Error: {e}")
        return

    if not entries:
        await interaction.followup.send("💤 The trading bot has no logged run yet.")
        return

    await interaction.followup.send(embed=to_embed(run_embed(entries[-1])))


@bot.tree.command(name="bot_today", description="Every run of the trading bot today")
@app_commands.describe(details="Also send the full details of each run (one message per run)")
async def bot_today(interaction: discord.Interaction, details: bool = False):
    await interaction.response.defer()

    try:
        entries = await load_runs()
    except (LogUnavailable, OSError) as e:
        await interaction.followup.send(f"Error: {e}")
        return

    today = date.today()

    if not entries_for_day(entries, today):
        await interaction.followup.send(no_run_today_message(entries))
        return

    await send_day(interaction, entries, today, details)


@bot.tree.command(name="bot_yesterday", description="Every run of the trading bot on the last day it ran before today")
@app_commands.describe(details="Also send the full details of each run (one message per run)")
async def bot_yesterday(interaction: discord.Interaction, details: bool = False):
    await interaction.response.defer()

    try:
        entries = await load_runs()
    except (LogUnavailable, OSError) as e:
        await interaction.followup.send(f"Error: {e}")
        return

    # Not strictly yesterday: weekends and market holidays have no run
    day = last_run_day_before(entries, date.today())

    if day is None:
        await interaction.followup.send("💤 The trading bot has no logged run before today.")
        return

    await send_day(interaction, entries, day, details)


# ── /taxes, /settle_taxes ─────────────────────────────────────────────────────

def dict_to_embed(spec: dict) -> discord.Embed:
    embed = discord.Embed(title=spec["title"], description=spec.get("description") or None, color=spec["color"])

    for f in spec["fields"]:
        embed.add_field(name=f["name"], value=f["value"], inline=f["inline"])

    return embed


def profile_name(data: dict, user_id: int) -> str:
    """Nom du profil inclus dans la réponse de /taxes, ou 'profile N' (ancien backend sans ce champ)."""
    return str((data or {}).get("profile_name") or f"profile {user_id}")


@bot.tree.command(name="taxes", description="Show the Belgian taxes owed by a profile")
@app_commands.describe(user_id="Profile ID", year="Only show this year's breakdown (totals stay all-time)")
async def taxes(interaction: discord.Interaction, user_id: int, year: int | None = None):
    await interaction.response.defer()
    try:
        data = await api_get(f"/api/profiles/{user_id}/taxes", params={"year": year} if year else None)
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    name = profile_name(data, user_id)
    await interaction.followup.send(embed=dict_to_embed(format_taxes_embed(data, name, year)))


class SettleView(discord.ui.View):
    """Boutons Confirm / Cancel du règlement ; seul l'utilisateur qui a lancé la commande peut cliquer."""

    def __init__(self, owner_id: int, user_id: int, expected_eur: float, amount_eur: float | None, request_id: str):
        super().__init__(timeout=60)
        self.owner_id = owner_id
        self.user_id = user_id
        self.expected_eur = expected_eur
        self.amount_eur = amount_eur
        self.request_id = request_id
        self.message = None
        self.done = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the person who ran the command can use these buttons.", ephemeral=True)

            return False

        return True

    def disable_all(self):
        for item in self.children:
            item.disabled = True

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.done:
            return

        self.done = True
        self.disable_all()
        self.stop()
        await interaction.response.defer()

        try:
            result = await api_post_json(
                f"/api/profiles/{self.user_id}/taxes/settle",
                {
                    "expected_outstanding_eur": self.expected_eur,
                    "amount_eur": self.amount_eur,
                    "source": "discord",
                    "request_id": self.request_id,
                },
            )
        except APIError as e:
            if e.status == 409:
                new = e.detail.get("outstanding_eur") if isinstance(e.detail, dict) else None
                text = f"⚠️ The amount changed to **{fmt_eur(new)}**, run the command again." if new is not None \
                    else "⚠️ The amount changed, run the command again."
            else:
                text = f"❌ {e}"

            await interaction.edit_original_response(content=text, embed=None, view=self)

            return
        except Exception as e:
            await interaction.edit_original_response(content=f"Error: {e}", embed=None, view=self)

            return

        await interaction.edit_original_response(content=None, embed=dict_to_embed(format_settle_result(result)), view=self)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.done:
            return

        self.done = True
        self.disable_all()
        self.stop()
        await interaction.response.edit_message(content="Cancelled, nothing paid.", embed=None, view=self)

    async def on_timeout(self):
        if self.done:
            return

        self.disable_all()

        if self.message is not None:
            try:
                await self.message.edit(content="⏱️ Timed out, nothing paid.", view=self)
            except discord.HTTPException:
                pass


@bot.tree.command(name="settle_taxes", description="Pay (or receive) the outstanding taxes from the profile's cash")
@app_commands.describe(user_id="Profile ID", amount_eur="Partial amount in EUR (default: everything outstanding)")
async def settle_taxes(interaction: discord.Interaction, user_id: int, amount_eur: app_commands.Range[float, 0.01, None] | None = None):
    await interaction.response.defer()
    try:
        data = await api_get(f"/api/profiles/{user_id}/taxes")
    except Exception as e:
        await interaction.followup.send(f"Error: {e}")
        return

    preview = format_settle_preview(data, amount_eur)
    embed = dict_to_embed(preview)

    if not preview["can_confirm"]:
        await interaction.followup.send(embed=embed)
        return

    view = SettleView(interaction.user.id, user_id, float(data.get("outstanding_eur")), amount_eur, str(interaction.id))
    view.message = await interaction.followup.send(embed=embed, view=view, wait=True)


# ── entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("DISCORD_TOKEN is not set in .env")
    bot.run(TOKEN)
