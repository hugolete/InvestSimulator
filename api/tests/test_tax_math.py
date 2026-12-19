import random

import pytest

from api.services.tax_math import cents_to_eur, compute_tob, round_half_up, tob_eur_cents


@pytest.mark.parametrize("amount,expected", [
    (0.125, 13), (2.675, 268), (0.005, 1), (0.004, 0), (1.005, 101),
    (-0.125, -13), (-2.675, -268), (0, 0), (412.30, 41230), (-0.004, 0),
])
def test_round_half_up(amount, expected):
    assert round_half_up(amount) == expected


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_round_half_up_rejects_non_finite(bad):
    with pytest.raises(ValueError):
        round_half_up(bad)


def test_cents_to_eur():
    assert cents_to_eur(41230) == 412.30
    assert cents_to_eur(-5) == -0.05


@pytest.mark.parametrize("category,rate", [("stock", 0.0035), ("etf_eea", 0.0012), ("fund_be_acc", 0.0132)])
def test_tob_rate_per_category(category, rate):
    assert compute_tob(4000, category, 1.0) == round(4000 * rate, 2)


def test_tob_example_from_plan():
    assert compute_tob(4000, "stock", 1.045) == 14.00


@pytest.mark.parametrize("category", ["none"])
def test_tob_none_is_zero(category):
    assert compute_tob(1_000_000, category, 1.1) == 0
    assert tob_eur_cents(1_000_000, category, 1.1) == (0, 0)


def test_tob_cap_reached_usd():
    # 600 000 $ * 0,35 % = 2 100 $ > plafond 1 600 € = 1 760 $ au taux 1,10
    assert compute_tob(600_000, "stock", 1.10) == 1760.00


def test_tob_cap_reached_cents():
    assert tob_eur_cents(600_000, "stock", 1.10) == (160_000, 176_000)


def test_tob_eur_cents_rounding_chain():
    eur_cents, usd_cents = tob_eur_cents(4000, "stock", 1.045)

    assert eur_cents == 1340
    assert usd_cents == round_half_up(13.40 * 1.045)


def test_tob_zero_amount():
    assert compute_tob(0, "stock", 1.1) == 0
    assert tob_eur_cents(0, "stock", 1.1) == (0, 0)


def test_tob_unknown_category():
    with pytest.raises(ValueError):
        compute_tob(100, "bitcoin", 1.1)

    with pytest.raises(ValueError):
        tob_eur_cents(100, "bitcoin", 1.1)


@pytest.mark.parametrize("gross,fx", [
    (-1, 1.1), (float("nan"), 1.1), (float("inf"), 1.1), (100, 0), (100, -1.1), (100, float("nan")),
])
def test_tob_invalid_inputs(gross, fx):
    with pytest.raises(ValueError):
        compute_tob(gross, "stock", fx)

    with pytest.raises(ValueError):
        tob_eur_cents(gross, "stock", fx)


def test_thousand_awkward_amounts_sum_exactly_in_cents():
    rng = random.Random(42)
    amounts = [round(rng.uniform(0.001, 5000), 3) for _ in range(1000)]
    cents = [round_half_up(a) for a in amounts]

    assert all(isinstance(c, int) for c in cents)
    assert sum(cents) == sum(round_half_up(a) for a in reversed(amounts))
    assert cents_to_eur(sum(cents)) == pytest.approx(sum(cents) / 100)
    # chaque centime est à moins d'un demi-centime du montant
    assert all(abs(c - a * 100) <= 0.5 + 1e-6 for c, a in zip(cents, amounts))


def test_thousand_tob_rows_sum_exactly():
    rng = random.Random(7)
    rows = [tob_eur_cents(rng.uniform(1, 50_000), "stock", 1.1734) for _ in range(1000)]

    assert sum(e for e, _ in rows) == sum(int(e) for e, _ in rows)
    assert all(e >= 0 and u >= 0 for e, u in rows)
