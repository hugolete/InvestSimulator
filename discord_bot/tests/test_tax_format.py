"""Tests de tax_format.py : embeds /taxes, aperçu /settle_taxes, répartition par année, champs /portfolio."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tax_format import (  # noqa: E402
    format_taxes_embed, format_settle_preview, format_settle_result, allocate_by_year, portfolio_tax_fields,
    truncate, brussels_day, COLOR_OK, COLOR_OWED, COLOR_ERROR, FIELD_VALUE_MAX,
)


def make_data(**over):
    data = {
        "tax_regime": "BE",
        "usd_per_eur_now": 1.25,
        "cash_usd": 1000.0,
        "can_settle": True,
        "booked_eur": 412.30,
        "settled_eur": 400.00,
        "outstanding_eur": 12.30,
        "outstanding_usd": 15.38,
        "by_type": {"TOB": 400.0, "CGT": 12.30},
        "by_year": [
            {"year": 2025, "booked_eur": 300.0, "settled_eur": 290.0, "outstanding_eur": 10.0},
            {"year": 2026, "booked_eur": 112.30, "settled_eur": 110.0, "outstanding_eur": 2.30},
        ],
        "by_asset": [{"asset_id": i, "symbol": f"SYM{i}", "booked_eur": 100.0 - i} for i in range(8)],
        "years": [{"year": 2026, "gains_eur": 2000.0, "losses_eur": 500.0, "net_gain_eur": 1500.0,
                   "exemption_total_eur": 1250.0, "exemption_used_eur": 1000.0, "exemption_remaining_eur": 250.0,
                   "compl_available_eur": 0, "compl_used_eur": 0, "cgt_due_eur": 0, "cgt_booked_eur": 0,
                   "tob_owed_eur": 100.0, "closed": False}],
        "settlements": [{"created_at": "2026-12-01T10:00:00", "tax_year": 2026, "amount_eur": 400.0,
                         "amount_usd": 468.0, "usd_per_eur": 1.17, "source": "discord"}],
    }
    data.update(over)

    return data


def field_map(embed):
    return {f["name"]: f["value"] for f in embed["fields"]}


def assert_fits(embed):
    for f in embed["fields"]:
        assert len(f["value"]) <= FIELD_VALUE_MAX
        assert f["value"]


# ── /taxes ───────────────────────────────────────────────────────────────────

def test_taxes_embed_debt_is_orange_with_everything():
    embed = format_taxes_embed(make_data(), "Alice")
    fields = field_map(embed)

    assert embed["title"] == "🧾 Taxes — Alice"
    assert embed["color"] == COLOR_OWED
    assert "€12.30" in fields["Outstanding"] and "$15.38" in fields["Outstanding"]
    assert fields["Booked"] == "€412.30"
    assert fields["Settled"] == "€400.00"
    assert "**TOB** €400.00" in fields["By tax"]
    assert "**2026**" in fields["By year"] and "**2025**" in fields["By year"]
    assert "Net gains: **€1,500.00**" in fields["📅 2026"]
    assert "€250.00" in fields["📅 2026"]
    assert "€400.00" in fields["Last settlement"] and "2026-12-01" in fields["Last settlement"]
    assert_fits(embed)


def test_taxes_embed_top_5_assets_only():
    fields = field_map(format_taxes_embed(make_data(), "Alice"))
    assets = fields["Top 5 assets (booked)"]

    assert assets.count("\n") == 4
    assert "SYM4" in assets and "SYM5" not in assets


def test_taxes_embed_nothing_owed_is_green():
    embed = format_taxes_embed(make_data(outstanding_eur=0.0, outstanding_usd=0.0), "Alice")

    assert embed["color"] == COLOR_OK


def test_taxes_embed_credit_in_your_favour():
    embed = format_taxes_embed(make_data(outstanding_eur=-20.0, outstanding_usd=-25.0), "Alice")
    outstanding = field_map(embed)["Outstanding"]

    assert "in your favour" in outstanding
    assert "-€20.00" in outstanding
    assert embed["color"] == COLOR_OWED


def test_taxes_embed_toggle_off_notice():
    embed = format_taxes_embed(make_data(tax_regime=None, outstanding_eur=0.0, outstanding_usd=0.0), "Alice")

    assert "off" in embed["description"]
    assert format_taxes_embed(make_data(), "Alice")["description"] == ""


def test_taxes_embed_empty_years_and_unknown_dollar():
    embed = format_taxes_embed(make_data(years=[], settlements=[], by_asset=[], outstanding_usd=None), "Alice")
    fields = field_map(embed)

    assert not any(name.startswith("📅") for name in fields)
    assert "Last settlement" not in fields
    assert fields["Outstanding"] == "€12.30"
    assert_fits(embed)


def test_taxes_embed_year_filter_picks_that_year():
    years = [{"year": 2025, "net_gain_eur": 111.0, "exemption_remaining_eur": 5.0, "exemption_total_eur": 1250.0},
             {"year": 2026, "net_gain_eur": 222.0, "exemption_remaining_eur": 6.0, "exemption_total_eur": 1250.0}]
    embed = format_taxes_embed(make_data(years=years), "Alice", year=2025)

    assert "€111.00" in field_map(embed)["📅 2025"]
    assert "2025" in embed["description"]


def test_taxes_embed_long_lists_are_truncated():
    by_year = [{"year": 1900 + i, "booked_eur": 1e9, "settled_eur": 1e9, "outstanding_eur": 1e9} for i in range(60)]
    by_type = {f"TYPE_{i}_" + "X" * 40: 1e9 + i for i in range(60)}
    by_asset = [{"symbol": "S" * 500, "booked_eur": 1.0} for _ in range(8)]
    embed = format_taxes_embed(make_data(by_year=by_year, by_type=by_type, by_asset=by_asset), "Alice")

    assert_fits(embed)
    assert len(embed["fields"]) <= 25


def test_truncate():
    assert truncate("abc", 5) == "abc"
    assert truncate("x" * 30, 10) == "x" * 9 + "…"


# ── /settle_taxes ────────────────────────────────────────────────────────────

def test_preview_full_payment():
    preview = format_settle_preview(make_data(outstanding_eur=100.0, outstanding_usd=125.0,
                                              by_year=[{"year": 2025, "outstanding_eur": 60.0},
                                                       {"year": 2026, "outstanding_eur": 40.0}]))
    fields = field_map(preview)

    assert preview["can_confirm"] is True
    assert preview["amount_eur"] == 100.0
    assert preview["direction"] == "pay"
    assert fields["Pay"].startswith("€100.00 → $125.00")
    assert fields["Cash"] == "$1,000.00 → **$875.00**"
    assert "**2025** €60.00" in fields["Allocation (oldest year first)"]
    assert "**2026** €40.00" in fields["Allocation (oldest year first)"]
    assert_fits(preview)


def test_preview_partial_allocates_oldest_year_first():
    data = make_data(outstanding_eur=100.0, by_year=[{"year": 2025, "outstanding_eur": 60.0},
                                                     {"year": 2026, "outstanding_eur": 40.0}])
    preview = format_settle_preview(data, amount_eur=50.0)
    alloc = field_map(preview)["Allocation (oldest year first)"]

    assert preview["can_confirm"] is True
    assert preview["amount_eur"] == 50.0
    assert alloc == "**2025** €50.00"
    assert field_map(preview)["Outstanding after"] == "€50.00"


def test_preview_insufficient_cash_refuses():
    preview = format_settle_preview(make_data(outstanding_eur=1000.0, cash_usd=100.0, can_settle=False))

    assert preview["can_confirm"] is False
    assert preview["color"] == COLOR_ERROR
    assert "Insufficient cash" in preview["description"]
    assert "$1,250.00" in preview["description"] and "$100.00" in preview["description"]


def test_preview_partial_ok_even_if_full_is_not_affordable():
    data = make_data(outstanding_eur=1000.0, cash_usd=100.0, can_settle=False,
                     by_year=[{"year": 2026, "outstanding_eur": 1000.0}])
    preview = format_settle_preview(data, amount_eur=40.0)

    assert preview["can_confirm"] is True


def test_preview_amount_over_outstanding_refuses():
    preview = format_settle_preview(make_data(outstanding_eur=12.30), amount_eur=20.0)

    assert preview["can_confirm"] is False
    assert "more than" in preview["description"]


def test_preview_nothing_owed_refuses():
    preview = format_settle_preview(make_data(outstanding_eur=0.0))

    assert preview["can_confirm"] is False
    assert "Nothing is owed" in preview["description"]


def test_preview_credit_is_received():
    data = make_data(outstanding_eur=-30.0, by_year=[{"year": 2026, "outstanding_eur": -30.0}], cash_usd=0.0)
    preview = format_settle_preview(data)
    fields = field_map(preview)

    assert preview["can_confirm"] is True
    assert preview["direction"] == "receive"
    assert preview["amount_eur"] == 30.0
    assert fields["Cash"] == "$0.00 → **$37.50**"
    assert "Receive" in fields


def test_preview_unknown_rate_refuses():
    assert format_settle_preview(make_data(usd_per_eur_now=None))["can_confirm"] is False


def test_settle_result():
    result = {"direction": "pay", "amount_eur": 100.0, "amount_usd": 125.0, "cash_before_usd": 1000.0,
              "cash_after_usd": 875.0, "outstanding_eur": 0.0, "allocation": [{"year": 2026, "amount_eur": 100.0}],
              "already_processed": True}
    embed = format_settle_result(result)

    assert "already processed" in embed["title"]
    assert field_map(embed)["Cash"] == "$1,000.00 → **$875.00**"


# ── allocation ───────────────────────────────────────────────────────────────

def test_allocation_oldest_first_skips_settled_years():
    by_year = [{"year": 2027, "outstanding_eur": 30.0}, {"year": 2025, "outstanding_eur": 0.0},
               {"year": 2026, "outstanding_eur": 20.0}]

    assert allocate_by_year(by_year, 35.0) == [{"year": 2026, "amount_eur": 20.0}, {"year": 2027, "amount_eur": 15.0}]


def test_allocation_exact_cents_and_overflow():
    by_year = [{"year": 2026, "outstanding_eur": 0.1}, {"year": 2027, "outstanding_eur": 0.2}]
    alloc = allocate_by_year(by_year, 0.3)

    assert sum(round(a["amount_eur"] * 100) for a in alloc) == 30
    assert allocate_by_year(by_year, 5.0) == [{"year": 2026, "amount_eur": 0.1}, {"year": 2027, "amount_eur": 0.2}]
    assert allocate_by_year([], 5.0) == []


def test_allocation_credit_uses_negative_years():
    by_year = [{"year": 2025, "outstanding_eur": 10.0}, {"year": 2026, "outstanding_eur": -8.0}]

    assert allocate_by_year(by_year, 8.0, "receive") == [{"year": 2026, "amount_eur": 8.0}]


# ── /portfolio ───────────────────────────────────────────────────────────────

def test_portfolio_fields_when_taxed_or_owed():
    fields = portfolio_tax_fields({"tax_regime": "BE", "taxes_outstanding_eur": 12.3, "taxes_outstanding_usd": 15.38,
                                   "net_worth_usd": 5000.0})

    assert [f["name"] for f in fields] == ["Taxes owed", "Worth after taxes"]
    assert "€12.30" in fields[0]["value"] and fields[1]["value"] == "$5,000.00"
    assert portfolio_tax_fields({"tax_regime": None, "taxes_outstanding_eur": 5.0})


def test_portfolio_fields_absent_when_nothing():
    assert portfolio_tax_fields({}) == []
    assert portfolio_tax_fields({"tax_regime": None, "taxes_outstanding_eur": 0}) == []


def test_portfolio_fields_tolerate_missing_keys():
    fields = portfolio_tax_fields({"tax_regime": "BE"})

    assert len(fields) == 1 and "€0.00" in fields[0]["value"]


def test_brussels_day_converts_utc_dates():
    assert brussels_day("2026-12-31T23:30:00+00:00") == "2027-01-01"
    assert brussels_day("2026-12-31T23:30:00") == "2027-01-01"  # ancien format sans fuseau = UTC
    assert brussels_day("2026-06-15T10:00:00+00:00") == "2026-06-15"
    assert brussels_day(None) == "?"
