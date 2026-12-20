"""Taxes belges, étape 3 : lots FIFO, cessions, compteurs annuels, comptabilisation courante, rattrapage."""
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from api.db.models import Asset, Order, TaxEvent, TaxLot, TaxLotDisposal, TaxYear, Trade, User, UserAsset
from api.scripts.build_tax_lots import build_tax_lots
from api.scripts.enable_be_taxes import BackfillMissingError, enable_be_taxes
from api.services import tax_lots
from api.services.orders import check_triggers
from api.services.tax_lots import (
    MissingTaxLotError, book_cgt_ytd, exemption_total_cents, get_or_create_tax_year, record_buy,
    record_sell, recompute_tax_year,
)
from api.services.taxes import get_totals, is_taxed
from api.services.trade import buy_asset, sell_asset


RATE = 1.10  # voir fake_fx_rate dans conftest.py
NOW_YEAR = datetime.now(timezone.utc).year


def utc(year, month=3, day=1):
    return datetime(year, month, day, 12, 0, tzinfo=timezone.utc)


def make_user(session, name="alice", regime="BE", cash=100_000.0):
    user = User(name=name, tax_regime=regime)
    session.add(user)
    session.flush()
    session.add(UserAsset(user_id=user.id, asset_id=4, quantity=cash))
    session.commit()

    return user


def asset(session, symbol="AAPL"):
    return session.query(Asset).filter_by(symbol=symbol).first()


def cash_of(session, user):
    return session.query(UserAsset).filter_by(user_id=user.id, asset_id=4).first().quantity


def buy(session, user, amount, price=100.0, symbol="AAPL"):
    with patch("api.services.trade.get_prix", return_value=price):
        return buy_asset(user, asset(session, symbol), amount, "USD", "test", session)


def sell(session, user, qty, price=100.0, symbol="AAPL"):
    with patch("api.services.trade.get_prix", return_value=price):
        return sell_asset(user, asset(session, symbol), qty, "USD", "test", session)


def fake_trade(session, user, side, qty, price, ts, rate=1.0, symbol="AAPL"):
    """Trade écrit directement (date maîtrisée, trésorerie intacte), à passer à record_buy / record_sell."""
    trade = Trade(
        user_id=user.id, asset_id=asset(session, symbol).id, side=side, quantity=qty, price=price,
        timestamp=ts, usd_per_eur=rate,
    )
    session.add(trade)
    session.flush()

    return trade


def realize(session, user, ts, gain_eur, symbol="AAPL", rate=1.0):
    """Réalise exactement `gain_eur` (taux 1.0 : USD = EUR) comme le fait sell_asset ; renvoie le CGT inscrit."""
    cost = 100_000.0
    buy_trade = fake_trade(session, user, "BUY", 1.0, cost, ts, rate, symbol)
    record_buy(session, user, asset(session, symbol), buy_trade, rate)
    sell_trade = fake_trade(session, user, "SELL", 1.0, cost + gain_eur, ts, rate, symbol)
    record_sell(session, user, asset(session, symbol), sell_trade, rate)

    if is_taxed(user):
        return book_cgt_ytd(session, user, sell_trade, rate)

    return 0.0


def events(session, user, *types):
    query = session.query(TaxEvent).filter_by(user_id=user.id)

    if types:
        query = query.filter(TaxEvent.tax_type.in_(types))

    return query.order_by(TaxEvent.id).all()


# ---------------------------------------------------------------------------
# Toggle (§1b)
# ---------------------------------------------------------------------------

def test_untaxed_profile_records_lots_and_untaxed_disposals(test_db):
    with test_db() as s:
        user = make_user(s, regime=None)
        buy(s, user, 1000.0)
        sell(s, user, 5.0, price=200.0)

        assert s.query(TaxLot).count() == 1
        disposal = s.query(TaxLotDisposal).one()

        assert disposal.taxed is False
        # produit 5 x 200 / 1.10 = 909.09 EUR, coût 5 x 100 / 1.10 = 454.55 EUR
        assert disposal.proceeds_eur_cents == 90909
        assert disposal.cost_eur_cents == 45455
        assert disposal.gain_eur_cents == 45454
        assert s.query(TaxEvent).count() == 0
        assert s.query(TaxYear).count() == 0
        assert s.info.get("cgt") == 0.0


def test_switching_on_mid_year_ignores_earlier_gains_and_gives_full_exemption(test_db):
    with test_db() as s:
        user = make_user(s, regime=None)
        realize(s, user, utc(2026, 3), 50_000)  # gain réalisé hors régime : ne compte pas
        user.tax_regime = "BE"
        s.commit()

        assert realize(s, user, utc(2026, 6), 4_000) == 0.0
        row = s.get(TaxYear, (user.id, 2026))

        assert row.cgt_gains_eur_cents == 400_000
        assert exemption_total_cents(row) == 1_000_000
        assert events(s, user, "CGT") == []


def test_off_then_on_same_year_keeps_counters(test_db):
    with test_db() as s:
        user = make_user(s)
        realize(s, user, utc(2026, 3), 8_000)
        user.tax_regime = None
        realize(s, user, utc(2026, 4), 30_000)  # non taxé : ignoré
        user.tax_regime = "BE"
        delta = realize(s, user, utc(2026, 5), 4_000)

        # 8 000 + 4 000 = 12 000 : 2 000 au-dessus de l'exonération (pas un deuxième 10 000)
        assert delta == 200.0
        assert s.get(TaxYear, (user.id, 2026)).cgt_gains_eur_cents == 1_200_000


def test_switching_off_keeps_what_is_owed(test_db):
    with test_db() as s:
        user = make_user(s)
        realize(s, user, utc(2026, 3), 20_000)
        owed = get_totals(s, user.id)["outstanding_eur"]
        user.tax_regime = None
        realize(s, user, utc(2026, 4), -5_000)

        assert owed == 1000.0
        assert get_totals(s, user.id)["outstanding_eur"] == owed


# ---------------------------------------------------------------------------
# FIFO (§4a)
# ---------------------------------------------------------------------------

def test_fifo_partial_sell_consumes_first_lot(test_db):
    with test_db() as s:
        user = make_user(s)
        buy(s, user, 1000.0, price=100.0)  # 10 unités
        buy(s, user, 2000.0, price=200.0)  # 10 unités
        sell(s, user, 4.0, price=300.0)
        lots = s.query(TaxLot).order_by(TaxLot.id).all()

        assert lots[0].qty_remaining == pytest.approx(6.0)
        assert lots[1].qty_remaining == pytest.approx(10.0)
        assert s.query(TaxLotDisposal).one().lot_id == lots[0].id


def test_fifo_sell_spanning_two_lots(test_db):
    with test_db() as s:
        user = make_user(s)
        buy(s, user, 1000.0, price=100.0)
        buy(s, user, 2000.0, price=200.0)
        sell(s, user, 15.0, price=300.0)
        lots = s.query(TaxLot).order_by(TaxLot.id).all()
        disposals = s.query(TaxLotDisposal).order_by(TaxLotDisposal.id).all()

        assert lots[0].qty_remaining == 0.0
        assert lots[1].qty_remaining == pytest.approx(5.0)
        assert [d.lot_id for d in disposals] == [lots[0].id, lots[1].id]
        assert [d.qty for d in disposals] == [pytest.approx(10.0), pytest.approx(5.0)]
        # produit arrondi une fois par cession
        assert disposals[0].proceeds_eur_cents == round(10 * 300 / RATE * 100)
        assert disposals[1].proceeds_eur_cents == round(5 * 300 / RATE * 100)


def test_max_button_leftover_closes_the_lot(test_db):
    with test_db() as s:
        user = make_user(s)
        buy(s, user, 2500.0, price=173.06)
        held = s.query(UserAsset).filter_by(user_id=user.id, asset_id=60).first().quantity
        sell(s, user, round(held, 8) - 5e-9, price=180.0)  # la valeur arrondie de /positions

        lot = s.query(TaxLot).one()

        assert lot.qty_remaining == 0.0


def test_sell_without_lot_is_refused_and_rolled_back(test_db):
    with test_db() as s:
        user = make_user(s)
        s.add(UserAsset(user_id=user.id, asset_id=60, quantity=5.0))
        s.commit()
        cash_before = cash_of(s, user)

        with pytest.raises(MissingTaxLotError):
            sell(s, user, 5.0)

        assert s.query(Trade).count() == 0
        assert s.query(TaxLotDisposal).count() == 0
        assert s.query(TaxEvent).count() == 0
        assert cash_of(s, user) == cash_before
        assert s.query(UserAsset).filter_by(user_id=user.id, asset_id=60).first().quantity == 5.0


def test_crypto_gets_lots_too(test_db):
    with test_db() as s:
        user = make_user(s)
        buy(s, user, 5000.0, price=50_000.0, symbol="BTC")
        sell(s, user, 0.05, price=60_000.0, symbol="BTC")

        assert s.query(TaxLot).count() == 1
        assert s.query(TaxLotDisposal).one().gain_eur_cents > 0


# ---------------------------------------------------------------------------
# Gain en EUR : l'effet du change (§4a)
# ---------------------------------------------------------------------------

def test_fx_move_creates_a_gain_at_constant_usd_price(test_db):
    rate = {"value": 1.10}

    with test_db() as s, patch("api.services.fx.get_usd_per_eur", side_effect=lambda at=None: rate["value"]):
        user = make_user(s)
        buy(s, user, 1100.0, price=100.0)  # 11 unités, coût 1 000 EUR au taux 1.10
        rate["value"] = 1.00
        sell(s, user, 11.0, price=100.0)   # produit 1 100 EUR au taux 1.00

        disposal = s.query(TaxLotDisposal).one()

        assert disposal.cost_eur_cents == 100_000
        assert disposal.proceeds_eur_cents == 110_000
        assert disposal.gain_eur_cents == 10_000


# ---------------------------------------------------------------------------
# Step-up (§4a)
# ---------------------------------------------------------------------------

def stepped_lot_sale(session, user, sale_price, sold_at, v2025=80.0, bought_price=100.0):
    """Lot acquis avant 2026 (coût historique 100 EUR, valeur 31/12/2025 = v2025), 1 unité vendue à sale_price."""
    buy_trade = fake_trade(session, user, "BUY", 1.0, bought_price, utc(2024, 5))
    record_buy(session, user, asset(session), buy_trade, 1.0, step_up_unit_eur=v2025)
    sell_trade = fake_trade(session, user, "SELL", 1.0, sale_price, sold_at)
    record_sell(session, user, asset(session), sell_trade, 1.0)

    return session.query(TaxLotDisposal).one()


def test_step_up_lot_fields(test_db):
    with test_db() as s:
        user = make_user(s)
        buy_trade = fake_trade(s, user, "BUY", 1.0, 100.0, utc(2024, 5))
        lot = record_buy(s, user, asset(s), buy_trade, 1.0, step_up_unit_eur=80.0)

        assert lot.stepped_up is True
        assert lot.unit_cost_eur == 80.0
        assert lot.historical_unit_cost_eur == 100.0


def test_step_up_historical_cost_caps_gain_at_zero(test_db):
    with test_db() as s:
        user = make_user(s)
        disposal = stepped_lot_sale(s, user, 90.0, utc(2026, 6))  # entre 80 (31/12/2025) et 100 (historique)

        assert disposal.gain_eur_cents == 0
        assert disposal.cost_eur_cents == disposal.proceeds_eur_cents


def test_step_up_gain_above_historical_cost(test_db):
    with test_db() as s:
        user = make_user(s)
        disposal = stepped_lot_sale(s, user, 120.0, utc(2026, 6))

        assert disposal.gain_eur_cents == 2_000  # 120 - max(80, 100)


def test_step_up_sale_below_value_2025_is_a_real_loss(test_db):
    with test_db() as s:
        user = make_user(s)
        disposal = stepped_lot_sale(s, user, 70.0, utc(2026, 6))

        assert disposal.gain_eur_cents == -1_000  # 70 - 80, jamais 70 - 100


def test_step_up_historical_option_ignored_after_2030(test_db):
    with test_db() as s:
        user = make_user(s)
        disposal = stepped_lot_sale(s, user, 90.0, utc(2031, 6))

        assert disposal.gain_eur_cents == 1_000  # 90 - 80 : le coût historique n'est plus admis


def test_step_up_with_value_2025_above_historical_uses_value_2025(test_db):
    with test_db() as s:
        user = make_user(s)
        disposal = stepped_lot_sale(s, user, 110.0, utc(2026, 6), v2025=100.0, bought_price=80.0)

        assert disposal.gain_eur_cents == 1_000


# ---------------------------------------------------------------------------
# Comptabilisation courante (§4b, §4c)
# ---------------------------------------------------------------------------

def test_running_booking_example_table(test_db):
    with test_db() as s:
        user = make_user(s)

        assert realize(s, user, utc(2026, 3), 6_000) == 0.0
        assert realize(s, user, utc(2026, 4), 7_000) == 300.0
        assert realize(s, user, utc(2026, 5), -2_000) == -200.0

        booked = events(s, user, "CGT", "CGT_ADJ")

        assert [(e.tax_type, e.amount_eur_cents) for e in booked] == [("CGT", 30_000), ("CGT_ADJ", -20_000)]
        assert all(e.trade_id is not None and e.tax_year == 2026 for e in booked)
        assert get_totals(s, user.id)["outstanding_eur"] == 100.0

        row = s.get(TaxYear, (user.id, 2026))

        assert (row.cgt_gains_eur_cents, row.cgt_losses_eur_cents) == (1_300_000, 200_000)
        assert row.cgt_due_eur_cents == row.cgt_booked_eur_cents == 10_000


def test_gains_under_exemption_book_nothing(test_db):
    with test_db() as s:
        user = make_user(s)
        realize(s, user, utc(2026, 3), 9_999)

        assert events(s, user, "CGT", "CGT_ADJ") == []


def test_cgt_never_goes_below_zero(test_db):
    with test_db() as s:
        user = make_user(s)
        realize(s, user, utc(2026, 3), 12_000)   # dû 200
        realize(s, user, utc(2026, 4), -50_000)  # le net devient négatif

        assert get_totals(s, user.id)["by_type"].get("CGT", 0) + get_totals(s, user.id)["by_type"].get("CGT_ADJ", 0) == 0
        assert s.get(TaxYear, (user.id, 2026)).cgt_due_eur_cents == 0

        realize(s, user, utc(2026, 5), -1_000)  # une autre perte ne crée aucune ligne

        assert get_totals(s, user.id)["outstanding_eur"] == 0.0


def test_sell_asset_books_cgt_and_exposes_it(test_db):
    with test_db() as s:
        user = make_user(s, cash=1_000_000.0)
        buy(s, user, 50_000.0, price=100.0)  # 500 unités
        sell(s, user, 500.0, price=500.0)    # produit 250 000 USD

        # produit 227 272.73 EUR, coût 45 454.55 EUR, gain 181 818.18 EUR, dû 10 % x (181 818.18 - 10 000)
        cgt = events(s, user, "CGT")

        assert len(cgt) == 1
        assert cgt[0].amount_eur_cents == 1_718_182
        assert s.info["cgt"] == 17181.82


def test_counters_equal_recompute(test_db):
    with test_db() as s:
        user = make_user(s, cash=1_000_000.0)
        buy(s, user, 50_000.0, price=100.0)
        sell(s, user, 100.0, price=400.0)
        user.tax_regime = None
        sell(s, user, 100.0, price=400.0)
        user.tax_regime = "BE"
        sell(s, user, 100.0, price=50.0)  # moins-value
        s.commit()

        row = s.get(TaxYear, (user.id, NOW_YEAR))
        fields = [
            "cgt_gains_eur_cents", "cgt_losses_eur_cents", "exemption_base_eur_cents", "compl_available_eur_cents",
            "compl_cap_eur_cents", "cgt_due_eur_cents", "cgt_booked_eur_cents", "compl_used_eur_cents",
            "compl_created_eur_cents", "tob_owed_eur_cents",
        ]
        incremental = {f: getattr(row, f) for f in fields}

        assert incremental["tob_owed_eur_cents"] > 0
        assert incremental["cgt_losses_eur_cents"] > 0

        recompute_tax_year(s, user.id, NOW_YEAR)

        assert {f: getattr(row, f) for f in fields} == incremental


# ---------------------------------------------------------------------------
# Changement d'année : exonération complémentaire (§4b)
# ---------------------------------------------------------------------------

def test_year_change_example_1_no_gain_gives_complementary_1000(test_db):
    with test_db() as s:
        user = make_user(s)
        get_or_create_tax_year(s, user.id, 2026)
        row27 = get_or_create_tax_year(s, user.id, 2027)

        assert s.get(TaxYear, (user.id, 2026)).closed is True
        assert s.get(TaxYear, (user.id, 2026)).compl_created_eur_cents == 100_000
        assert row27.compl_available_eur_cents == 100_000
        assert exemption_total_cents(row27) == 1_100_000  # 10 000 + 1 000


def test_year_change_example_2_base_used_above_1000_creates_no_tranche(test_db):
    with test_db() as s:
        user = make_user(s)
        get_or_create_tax_year(s, user.id, 2026)
        realize(s, user, utc(2027, 3), 7_500)  # 1 000 complémentaire + 6 500 de base
        row28 = get_or_create_tax_year(s, user.id, 2028)
        row27 = s.get(TaxYear, (user.id, 2027))

        assert row27.compl_used_eur_cents == 100_000
        assert row27.compl_created_eur_cents == 0
        assert row28.compl_available_eur_cents == 0
        assert exemption_total_cents(row28) == 1_000_000  # base seule


def test_year_change_example_3_tranche_is_next_amount_minus_base_used(test_db):
    with test_db() as s:
        user = make_user(s)
        get_or_create_tax_year(s, user.id, 2026)
        realize(s, user, utc(2027, 3), 1_500)  # 1 000 complémentaire + 500 de base
        row28 = get_or_create_tax_year(s, user.id, 2028)
        row27 = s.get(TaxYear, (user.id, 2027))

        assert row27.compl_used_eur_cents == 100_000
        assert row27.compl_created_eur_cents == 50_000  # 1 000 - 500
        assert row28.compl_available_eur_cents == 50_000


def test_complementary_is_used_before_the_base(test_db):
    with test_db() as s:
        user = make_user(s)
        get_or_create_tax_year(s, user.id, 2026)
        realize(s, user, utc(2027, 3), 800)
        row28 = get_or_create_tax_year(s, user.id, 2028)
        row27 = s.get(TaxYear, (user.id, 2027))

        assert row27.compl_used_eur_cents == 80_000  # tout sur la complémentaire, base intacte
        assert row27.compl_created_eur_cents == 100_000
        assert row28.compl_available_eur_cents == 100_000 - 80_000 + 100_000


def test_complementary_usage_is_capped_and_pile_keeps_the_rest(test_db):
    with test_db() as s:
        user = make_user(s)
        row = get_or_create_tax_year(s, user.id, 2027)
        row.compl_available_eur_cents = 600_000  # réserve de 6 000 > plafond de 5 000
        s.flush()

        assert exemption_total_cents(row) == 1_000_000 + 500_000

        realize(s, user, utc(2027, 3), 20_000)
        row28 = get_or_create_tax_year(s, user.id, 2028)

        assert row.compl_used_eur_cents == 500_000
        assert row.compl_created_eur_cents == 0  # base entièrement utilisée
        assert row28.compl_available_eur_cents == 100_000  # le reste de la réserve est conservé


def test_2026_has_no_complementary_exemption(test_db):
    with test_db() as s:
        user = make_user(s)
        row = get_or_create_tax_year(s, user.id, 2026)
        row.compl_available_eur_cents = 300_000  # même avec une réserve, le plafond 2026 est 0
        s.flush()

        assert exemption_total_cents(row) == 1_000_000


def test_skipped_years_still_transmit_tranches(test_db):
    with test_db() as s:
        user = make_user(s)
        get_or_create_tax_year(s, user.id, 2026)
        row29 = get_or_create_tax_year(s, user.id, 2029)

        assert [s.get(TaxYear, (user.id, y)).closed for y in (2026, 2027, 2028)] == [True, True, True]
        assert row29.compl_available_eur_cents == 300_000  # 3 tranches de 1 000 (2026, 2027, 2028)
        assert s.get(TaxYear, (user.id, 2029)).closed is False


def test_previous_year_marked_closed_and_new_year_starts_at_zero(test_db):
    with test_db() as s:
        user = make_user(s)
        realize(s, user, utc(2026, 3), 20_000)
        realize(s, user, utc(2027, 3), 1_000)
        row27 = s.get(TaxYear, (user.id, 2027))

        assert s.get(TaxYear, (user.id, 2026)).closed is True
        assert row27.cgt_gains_eur_cents == 100_000
        assert row27.cgt_booked_eur_cents == 0


# ---------------------------------------------------------------------------
# Ordres, trésorerie, atomicité
# ---------------------------------------------------------------------------

def test_triggered_take_profit_on_taxed_profile_books_tob_and_cgt(test_db):
    with test_db() as s:
        user = make_user(s, cash=1_000_000.0)
        buy(s, user, 50_000.0, price=100.0)
        s.add(Order(user_id=user.id, asset_id=60, order_type="TAKE_PROFIT", target_percentage=400.0,
                    trigger_price=400.0, quantity=500.0))
        s.commit()

        with patch("api.services.orders.get_price_for", return_value=500.0), \
                patch("api.services.trade.get_prix", return_value=500.0):
            check_triggers(s)

        sell_trade = s.query(Trade).filter_by(side="SELL").one()
        tob = [e for e in events(s, user, "TOB") if e.trade_id == sell_trade.id]
        cgt = [e for e in events(s, user, "CGT") if e.trade_id == sell_trade.id]

        assert len(tob) == 1
        assert len(cgt) == 1 and cgt[0].amount_eur_cents > 0
        assert s.query(Order).count() == 0


def test_triggered_stop_loss_on_taxed_profile_books_tob_and_a_loss(test_db):
    with test_db() as s:
        user = make_user(s)
        buy(s, user, 1000.0, price=100.0)
        s.add(Order(user_id=user.id, asset_id=60, order_type="STOP_LOSS", target_percentage=-5.0,
                    trigger_price=95.0, quantity=10.0))
        s.commit()

        with patch("api.services.orders.get_price_for", return_value=90.0), \
                patch("api.services.trade.get_prix", return_value=90.0):
            check_triggers(s)

        disposal = s.query(TaxLotDisposal).one()

        assert disposal.taxed is True and disposal.gain_eur_cents < 0
        assert len(events(s, user, "TOB")) == 2
        assert s.get(TaxYear, (user.id, NOW_YEAR)).cgt_losses_eur_cents == -disposal.gain_eur_cents


def test_cash_identical_taxed_vs_untaxed(test_db):
    with test_db() as s:
        taxed = make_user(s, "taxed", "BE", 1_000_000.0)
        free = make_user(s, "free", None, 1_000_000.0)

        for user in (taxed, free):
            buy(s, user, 50_000.0, price=100.0)
            buy(s, user, 10_000.0, price=150.0)
            sell(s, user, 300.0, price=500.0)
            sell(s, user, 100.0, price=80.0)

        assert cash_of(s, taxed) == cash_of(s, free)
        assert events(s, taxed, "CGT") and not events(s, free)


def test_failure_in_record_sell_rolls_back_the_trade(test_db):
    with test_db() as s:
        user = make_user(s)
        buy(s, user, 1000.0)
        cash_before = cash_of(s, user)

        with patch("api.services.trade.record_sell", side_effect=RuntimeError("boom")):
            with pytest.raises(RuntimeError):
                sell(s, user, 5.0, price=200.0)

        assert s.query(Trade).filter_by(side="SELL").count() == 0
        assert cash_of(s, user) == cash_before
        assert s.query(TaxLot).one().qty_remaining == pytest.approx(10.0)
        assert len(events(s, user, "TOB")) == 1  # seul celui de l'achat


def test_failure_in_book_cgt_rolls_back_everything(test_db):
    with test_db() as s:
        user = make_user(s)
        buy(s, user, 1000.0)
        cash_before = cash_of(s, user)

        with patch("api.services.trade.book_cgt_ytd", side_effect=RuntimeError("boom")):
            with pytest.raises(RuntimeError):
                sell(s, user, 5.0, price=200.0)

        assert s.query(Trade).filter_by(side="SELL").count() == 0
        assert s.query(TaxLotDisposal).count() == 0
        assert s.query(TaxLot).one().qty_remaining == pytest.approx(10.0)
        assert cash_of(s, user) == cash_before


def test_failure_in_record_buy_rolls_back_the_trade(test_db):
    with test_db() as s:
        user = make_user(s)
        cash_before = cash_of(s, user)

        with patch("api.services.trade.record_buy", side_effect=RuntimeError("boom")):
            with pytest.raises(RuntimeError):
                buy(s, user, 1000.0)

        assert s.query(Trade).count() == 0
        assert s.query(TaxEvent).count() == 0
        assert cash_of(s, user) == cash_before


# ---------------------------------------------------------------------------
# Rattrapage (§4d) et mise en service
# ---------------------------------------------------------------------------

def seed_history(session):
    """Profil sans lots avec un achat de 2025, un achat de 2026 et une vente de 2026 (taux NULL)."""
    user = User(name="old", tax_regime=None)
    session.add(user)
    session.flush()
    session.add(UserAsset(user_id=user.id, asset_id=4, quantity=1000.0))
    aapl = asset(session)
    session.add_all([
        Trade(user_id=user.id, asset_id=aapl.id, side="BUY", quantity=10.0, price=100.0, timestamp=utc(2025, 6)),
        Trade(user_id=user.id, asset_id=aapl.id, side="BUY", quantity=10.0, price=150.0, timestamp=utc(2026, 2)),
        Trade(user_id=user.id, asset_id=aapl.id, side="SELL", quantity=15.0, price=200.0, timestamp=utc(2026, 3)),
    ])
    session.commit()

    return user


def moving_rate(at=None):
    return 1.0 + (at.month if at else 0) / 100


def test_backfill_builds_lots_disposals_and_report_row(test_db):
    with test_db() as s:
        user = seed_history(s)
        report = build_tax_lots(s, fx_func=moving_rate, price_func=lambda a: 120.0)
        lots = s.query(TaxLot).order_by(TaxLot.id).all()

        assert report["errors"] == []
        assert len(lots) == 2
        assert lots[0].stepped_up is True
        assert lots[0].unit_cost_eur == pytest.approx(120.0 / 1.12)  # taux du 31/12/2025
        assert lots[0].historical_unit_cost_eur == pytest.approx(100.0 / 1.06)
        assert lots[1].stepped_up is False
        assert all(t.usd_per_eur is not None for t in s.query(Trade).all())

        disposals = s.query(TaxLotDisposal).all()

        assert len(disposals) == 2 and all(d.taxed is False for d in disposals)
        assert s.query(TaxEvent).count() == 0

        row = s.get(TaxYear, (user.id, 2026))

        assert row.cgt_booked_eur_cents == 0 and row.cgt_gains_eur_cents == 0
        paid = report["users"][user.id]["would_have_paid_2026"]

        assert paid["gains_eur_cents"] > 0
        assert paid["tob_eur_cents"] > 0


def test_backfill_is_idempotent(test_db):
    with test_db() as s:
        seed_history(s)
        build_tax_lots(s, fx_func=moving_rate, price_func=lambda a: 120.0)
        first = [(l.buy_trade_id, l.qty_remaining, l.unit_cost_eur) for l in s.query(TaxLot).order_by(TaxLot.id)]
        disposals = s.query(TaxLotDisposal).count()

        build_tax_lots(s, fx_func=moving_rate, price_func=lambda a: 120.0)

        assert [(l.buy_trade_id, l.qty_remaining, l.unit_cost_eur) for l in s.query(TaxLot).order_by(TaxLot.id)] == first
        assert s.query(TaxLotDisposal).count() == disposals


def test_backfill_dry_run_writes_nothing(test_db):
    with test_db() as s:
        user = seed_history(s)
        backup = MagicMock()
        report = build_tax_lots(s, dry_run=True, fx_func=moving_rate, price_func=lambda a: 120.0, backup_func=backup)

        assert report["users"][user.id]["lots_created"] == 2
        assert s.query(TaxLot).count() == 0
        assert s.query(TaxLotDisposal).count() == 0
        assert s.query(TaxYear).count() == 0
        assert all(t.usd_per_eur is None for t in s.query(Trade).all())
        backup.assert_not_called()


def test_backfill_calls_backup_before_writing(test_db):
    with test_db() as s:
        seed_history(s)
        backup = MagicMock(return_value="x.bak")
        report = build_tax_lots(s, fx_func=moving_rate, price_func=lambda a: 120.0, backup_func=backup)

        backup.assert_called_once()
        assert report["backup"] == "x.bak"


def test_backfill_without_2025_price_warns_and_uses_real_cost(test_db):
    with test_db() as s:
        seed_history(s)
        report = build_tax_lots(s, fx_func=moving_rate, price_func=lambda a: None)
        first = s.query(TaxLot).order_by(TaxLot.id).first()

        assert first.stepped_up is False
        assert any("AAPL" in w for w in report["warnings"])


def test_backfill_reports_a_sell_without_history_and_keeps_other_profiles(test_db):
    with test_db() as s:
        good = seed_history(s)
        bad = User(name="bad", tax_regime=None)
        s.add(bad)
        s.flush()
        s.add(Trade(user_id=bad.id, asset_id=asset(s).id, side="SELL", quantity=1.0, price=10.0, timestamp=utc(2026, 3)))
        s.commit()

        report = build_tax_lots(s, fx_func=moving_rate, price_func=lambda a: 120.0)

        assert len(report["errors"]) == 1 and "bad" in report["errors"][0]
        assert good.id in report["users"]
        assert s.query(TaxLot).count() == 2


def test_backfill_single_user_option(test_db):
    with test_db() as s:
        user = seed_history(s)
        other = make_user(s, "other", None)
        s.add(Trade(user_id=other.id, asset_id=asset(s).id, side="BUY", quantity=1.0, price=10.0, timestamp=utc(2026, 3)))
        s.commit()

        build_tax_lots(s, user_id=user.id, fx_func=moving_rate, price_func=lambda a: 120.0)

        assert {l.user_id for l in s.query(TaxLot)} == {user.id}


def test_enable_be_taxes_refuses_without_backfill_then_works(test_db):
    with test_db() as s:
        user = seed_history(s)

        with pytest.raises(BackfillMissingError):
            enable_be_taxes(s)

        assert s.get(User, user.id).tax_regime is None

        build_tax_lots(s, fx_func=moving_rate, price_func=lambda a: 120.0)
        ids = enable_be_taxes(s, dry_run=True)

        assert ids == [user.id]
        assert s.get(User, user.id).tax_regime is None
        assert s.query(TaxEvent).count() == 0

        assert enable_be_taxes(s) == [user.id]
        assert s.get(User, user.id).tax_regime == "BE"

        changes = s.query(TaxEvent).all()

        assert [(e.tax_type, e.amount_eur_cents) for e in changes] == [("REGIME_CHANGE", 0)]
        assert enable_be_taxes(s) == []  # déjà fait : rien de plus
        assert s.query(TaxEvent).count() == 1


def test_enable_be_taxes_leaves_already_set_profiles_alone(test_db):
    with test_db() as s:
        already = make_user(s, "a", "BE")
        free = make_user(s, "f", None)

        assert enable_be_taxes(s) == [free.id]
        assert s.query(TaxEvent).filter_by(user_id=already.id).count() == 0
