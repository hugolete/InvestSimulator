"""Mise en forme des taxes belges pour Discord (/taxes, /settle_taxes, /portfolio).

Fonctions pures, sans import de discord : elles renvoient des dicts
{title, description, fields[{name, value, inline}], color} que bot.py transforme en discord.Embed.
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

BRUSSELS = ZoneInfo("Europe/Brussels")

COLOR_OK = 0x57F287      # vert : rien à payer
COLOR_OWED = 0xE67E22     # orange : des taxes à payer
COLOR_ERROR = 0xED4245    # rouge : règlement refusé
COLOR_PREVIEW = 0x5865F2  # bleu : aperçu de règlement

FIELD_VALUE_MAX = 1024
FIELD_NAME_MAX = 256
TOP_ASSETS = 5
MAX_YEARS_LINES = 10
MAX_TYPES_LINES = 12


def brussels_day(iso) -> str:
    """Jour à Bruxelles (AAAA-MM-JJ) d'une date ISO de l'API (UTC) ; '?' si absente."""
    if not iso:
        return "?"

    try:
        moment = datetime.fromisoformat(str(iso))
    except ValueError:
        return str(iso)[:10]

    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)

    return moment.astimezone(BRUSSELS).date().isoformat()


def truncate(text, limit=FIELD_VALUE_MAX) -> str:
    """Coupe un texte à `limit` caractères en finissant par '…'."""
    text = str(text)

    if len(text) <= limit:
        return text

    return text[:limit - 1].rstrip() + "…"


def to_float(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def fmt_eur(value) -> str:
    if value is None:
        return "N/A"

    v = to_float(value)

    return f"-€{abs(v):,.2f}" if v < 0 else f"€{v:,.2f}"


def fmt_usd(value) -> str:
    if value is None:
        return "N/A"

    v = to_float(value)

    return f"-${abs(v):,.2f}" if v < 0 else f"${v:,.2f}"


def eur_usd(eur, usd) -> str:
    """'€12.30 (≈ $14.39)' ; le dollar est omis quand il est inconnu."""
    if usd is None:
        return fmt_eur(eur)

    return f"{fmt_eur(eur)} (≈ {fmt_usd(usd)})"


def cents(value) -> int:
    return int(round(to_float(value) * 100))


def field(name, value, inline=False) -> dict:
    return {"name": truncate(name, FIELD_NAME_MAX), "value": truncate(value or "—"), "inline": inline}


def join_lines(lines, limit=FIELD_VALUE_MAX) -> str:
    """Assemble des lignes sans dépasser `limit` ; indique combien de lignes ont été omises."""
    kept = []
    size = 0

    for i, line in enumerate(lines):
        extra = len(line) + (1 if kept else 0)

        if size + extra > limit - 20:
            kept.append(f"… (+{len(lines) - i})")
            break

        kept.append(line)
        size += extra

    return truncate("\n".join(kept), limit)


def allocate_by_year(by_year, amount_eur, direction="pay") -> list:
    """Répartit un montant sur les années, de la plus ancienne à la plus récente.

    pay     -> années avec outstanding_eur > 0 ; receive -> années avec outstanding_eur < 0.
    Renvoie [{"year", "amount_eur"}] ; calcul en centimes pour éviter les écarts d'arrondi.
    """
    remaining = cents(abs(amount_eur))
    result = []

    for row in sorted(by_year or [], key=lambda r: r.get("year", 0)):
        if remaining <= 0:
            break

        out = cents(row.get("outstanding_eur"))
        room = out if direction == "pay" else -out

        if room <= 0:
            continue

        part = min(room, remaining)
        remaining -= part
        result.append({"year": row.get("year"), "amount_eur": part / 100})

    return result


def regime_off_notice(data) -> str | None:
    if data.get("tax_regime"):
        return None

    return "ℹ️ Taxes are **off** for this profile: no new tax is booked, but an old debt can still be settled."


def outstanding_line(data) -> str:
    out_eur = to_float(data.get("outstanding_eur"))
    text = eur_usd(data.get("outstanding_eur"), data.get("outstanding_usd"))

    if cents(out_eur) < 0:
        return f"{text}\n💚 Credit in your favour"

    return text


def types_lines(by_type) -> list:
    rows = sorted((by_type or {}).items(), key=lambda kv: -to_float(kv[1]))

    return [f"**{name}** {fmt_eur(amount)}" for name, amount in rows[:MAX_TYPES_LINES]]


def years_lines(by_year) -> list:
    rows = sorted(by_year or [], key=lambda r: r.get("year", 0), reverse=True)

    return [
        f"**{r.get('year')}** booked {fmt_eur(r.get('booked_eur'))} · settled {fmt_eur(r.get('settled_eur'))}"
        f" · due {fmt_eur(r.get('outstanding_eur'))}"
        for r in rows[:MAX_YEARS_LINES]
    ]


def assets_lines(by_asset) -> list:
    return [f"**{a.get('symbol', '?')}** {fmt_eur(a.get('booked_eur'))}" for a in (by_asset or [])[:TOP_ASSETS]]


def current_year_block(years, year=None) -> tuple | None:
    """(titre, texte) pour l'année demandée, sinon l'année la plus récente ; None si la liste est vide."""
    if not years:
        return None

    row = None

    if year is not None:
        row = next((y for y in years if y.get("year") == year), None)

    if row is None:
        row = max(years, key=lambda y: y.get("year", 0))

    lines = [
        f"Net gains: **{fmt_eur(row.get('net_gain_eur'))}**",
        f"Exemption remaining: **{fmt_eur(row.get('exemption_remaining_eur'))}**"
        f" / {fmt_eur(row.get('exemption_total_eur'))}",
    ]

    if to_float(row.get("cgt_due_eur")) > 0:
        lines.append(f"Capital gains tax due: {fmt_eur(row.get('cgt_due_eur'))}")

    if row.get("closed"):
        lines.append("🔒 Year closed")

    return f"📅 {row.get('year')}", "\n".join(lines)


def last_settlement_text(settlements) -> str | None:
    if not settlements:
        return None

    s = settlements[0]
    when = brussels_day(s.get("created_at"))
    amount = to_float(s.get("amount_eur"))
    verb = "Paid" if amount >= 0 else "Received"

    return f"{verb} {eur_usd(abs(amount), s.get('amount_usd'))} on {when}"


def format_taxes_embed(data, profile_name, year=None) -> dict:
    """Embed de /taxes à partir de la réponse GET /api/profiles/{id}/taxes."""
    data = data or {}
    outstanding = cents(data.get("outstanding_eur"))
    fields = []

    fields.append(field("Outstanding", outstanding_line(data), inline=False))
    fields.append(field("Booked", fmt_eur(data.get("booked_eur")), inline=True))
    fields.append(field("Settled", fmt_eur(data.get("settled_eur")), inline=True))

    types = types_lines(data.get("by_type"))

    if types:
        fields.append(field("By tax", join_lines(types)))

    years = years_lines(data.get("by_year"))

    if years:
        fields.append(field("By year", join_lines(years)))

    assets = assets_lines(data.get("by_asset"))

    if assets:
        fields.append(field(f"Top {TOP_ASSETS} assets (booked)", join_lines(assets)))

    block = current_year_block(data.get("years"), year)

    if block:
        fields.append(field(block[0], block[1]))

    last = last_settlement_text(data.get("settlements"))

    if last:
        fields.append(field("Last settlement", last))

    description = regime_off_notice(data) or ""

    if year is not None:
        description = (description + f"\nFiltered on year **{year}** (totals are all-time).").strip()

    return {
        "title": truncate(f"🧾 Taxes — {profile_name}", FIELD_NAME_MAX),
        "description": description,
        "fields": fields,
        "color": COLOR_OK if outstanding == 0 else COLOR_OWED,
    }


def refusal(reason) -> dict:
    return {
        "title": "🧾 Settle taxes — not possible",
        "description": reason,
        "fields": [],
        "color": COLOR_ERROR,
        "can_confirm": False,
    }


def format_settle_preview(data, amount_eur=None) -> dict:
    """Aperçu de /settle_taxes. Renvoie aussi `can_confirm`, `amount_eur` et `direction`.

    Montant = tout ce qui est dû, ou `amount_eur` (règlement partiel). Cas crédit (outstanding < 0) :
    la trésorerie est créditée du montant (valeur absolue).
    """
    data = data or {}
    outstanding_c = cents(data.get("outstanding_eur"))

    if outstanding_c == 0:
        return refusal("Nothing is owed: there is nothing to settle.")

    direction = "pay" if outstanding_c > 0 else "receive"
    max_c = abs(outstanding_c)

    if amount_eur is not None:
        amount_c = cents(amount_eur)

        if amount_c <= 0:
            return refusal("The amount must be greater than 0.")

        if amount_c > max_c:
            return refusal(f"You can't settle more than the outstanding amount ({fmt_eur(max_c / 100)}).")
    else:
        amount_c = max_c

    amount = amount_c / 100
    rate = data.get("usd_per_eur_now")

    if rate is None:
        return refusal("The EUR/USD rate is unavailable right now: try again later.")

    rate = to_float(rate)
    amount_usd = round(amount * rate, 2)
    cash = to_float(data.get("cash_usd"))

    if direction == "pay" and amount_usd > cash + 1e-9:
        return refusal(
            f"Insufficient cash: {fmt_usd(amount_usd)} needed, {fmt_usd(cash)} available.\n"
            "Settle a smaller amount with `amount_eur`, or sell something first."
        )

    cash_after = cash - amount_usd if direction == "pay" else cash + amount_usd
    verb = "Pay" if direction == "pay" else "Receive"
    allocation = allocate_by_year(data.get("by_year"), amount, direction)
    alloc_lines = [f"**{a['year']}** {fmt_eur(a['amount_eur'])}" for a in allocation]
    fields = [
        field(f"{verb}", f"{fmt_eur(amount)} → {fmt_usd(amount_usd)}\nRate: 1 € = ${rate:.4f}", inline=True),
        field("Cash", f"{fmt_usd(cash)} → **{fmt_usd(cash_after)}**", inline=True),
        field("Outstanding after", fmt_eur((outstanding_c - amount_c if direction == "pay" else outstanding_c + amount_c) / 100), inline=True),
    ]

    if alloc_lines:
        fields.append(field("Allocation (oldest year first)", join_lines(alloc_lines)))

    description = "Press **Confirm** to " + ("pay" if direction == "pay" else "receive") + " within 60 seconds."

    return {
        "title": "🧾 Settle taxes — confirmation" if direction == "pay" else "🧾 Receive tax credit — confirmation",
        "description": description,
        "fields": fields,
        "color": COLOR_PREVIEW,
        "can_confirm": True,
        "amount_eur": amount,
        "direction": direction,
    }


def format_settle_result(result) -> dict:
    """Embed du résultat de POST /taxes/settle."""
    result = result or {}
    paid = result.get("direction", "pay") == "pay"
    title = "✅ Taxes paid" if paid else "✅ Tax credit received"

    if result.get("already_processed"):
        title += " (already processed — nothing charged twice)"

    fields = [
        field("Amount", f"{fmt_eur(result.get('amount_eur'))} → {fmt_usd(result.get('amount_usd'))}", inline=True),
        field("Cash", f"{fmt_usd(result.get('cash_before_usd'))} → **{fmt_usd(result.get('cash_after_usd'))}**", inline=True),
        field("Outstanding now", fmt_eur(result.get("outstanding_eur")), inline=True),
    ]
    alloc = [f"**{a.get('year')}** {fmt_eur(a.get('amount_eur'))}" for a in result.get("allocation") or []]

    if alloc:
        fields.append(field("Allocation", join_lines(alloc)))

    return {"title": truncate(title, FIELD_NAME_MAX), "description": "", "fields": fields, "color": COLOR_OK}


def portfolio_tax_fields(data) -> list:
    """Champs à ajouter à /portfolio ; liste vide si taxes désactivées et rien à payer.

    Tolère l'absence des champs (ancienne API).
    """
    data = data or {}
    outstanding = data.get("taxes_outstanding_eur")

    if cents(outstanding) == 0 and data.get("tax_regime") != "BE":
        return []

    fields = [field("Taxes owed", eur_usd(outstanding or 0, data.get("taxes_outstanding_usd")), inline=True)]

    if data.get("net_worth_usd") is not None:
        fields.append(field("Worth after taxes", fmt_usd(data.get("net_worth_usd")), inline=True))

    return fields
