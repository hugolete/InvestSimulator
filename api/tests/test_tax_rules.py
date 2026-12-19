import logging

import pytest

from api.services import tax_rules_be as rules


def test_tob_rates_per_category():
    assert rules.tob_rule("stock") == {"rate": 0.0035, "cap_eur": 1600}
    assert rules.tob_rule("etf_eea") == {"rate": 0.0012, "cap_eur": 1300}
    assert rules.tob_rule("fund_be_acc") == {"rate": 0.0132, "cap_eur": 4000}
    assert rules.tob_rule("none")["rate"] == 0.0


def test_tob_unknown_category():
    with pytest.raises(ValueError, match="inconnue"):
        rules.tob_rule("bitcoin")


def test_cgt_known_years_no_warning(caplog):
    with caplog.at_level(logging.WARNING):
        assert rules.cgt_rules_for(2026)["complementary_eur"] == 0
        assert rules.cgt_rules_for(2027)["complementary_eur"] == 1000

    assert caplog.records == []


def test_cgt_future_year_uses_latest_with_warning(caplog):
    with caplog.at_level(logging.WARNING):
        result = rules.cgt_rules_for(2030)

    assert result == rules.CGT_RULES[2027]
    assert len(caplog.records) == 1
    assert "2030" in caplog.records[0].getMessage()


def test_cgt_past_year_uses_earliest_with_warning(caplog):
    with caplog.at_level(logging.WARNING):
        result = rules.cgt_rules_for(2020)

    assert result == rules.CGT_RULES[2026]
    assert len(caplog.records) == 1


def test_dividend_rules_fallback(caplog):
    assert rules.dividend_rules_for(2026)["be_rate"] == 0.30

    with caplog.at_level(logging.WARNING):
        assert rules.dividend_rules_for(2028) == rules.DIVIDEND_RULES[2026]

    assert len(caplog.records) == 1


def test_constants():
    assert rules.CGT_START.year == 2026
    assert rules.STEP_UP_DATE.isoformat() == "2025-12-31"
    assert rules.HISTORICAL_PRICE_OPTION_UNTIL.isoformat() == "2030-12-31"
