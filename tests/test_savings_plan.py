"""Tests für Sparplan (baselines.py) und Kennzahlen (metrics.py)."""

from datetime import date

import pandas as pd
import pytest

from vix_ko import baselines, metrics
from vix_ko.config import StrategyParams


def make_prices(trading_days, opens, closes=None):
    """Kurstabelle; ohne closes ist close = open + 1 (damit Open != Close)."""
    index = pd.DatetimeIndex(pd.to_datetime(trading_days))
    opens = pd.Series(opens, index=index, dtype=float)
    closes = opens + 1 if closes is None else pd.Series(closes, index=index, dtype=float)
    return pd.DataFrame({"open": opens, "high": closes, "low": opens, "close": closes})


# --------------------------------------------------------------- Kauftage


def test_first_trading_day_of_month_skips_holidays_and_weekends():
    # 01.01.2024 Neujahr (kein Handel), 01.06.2024 ist ein Samstag
    trading_days = pd.DatetimeIndex(
        ["2024-01-02", "2024-01-03", "2024-02-01", "2024-02-02", "2024-06-03", "2024-06-04"]
    )

    result = baselines.first_trading_days_of_month(trading_days)

    assert list(result) == list(pd.to_datetime(["2024-01-02", "2024-02-01", "2024-06-03"]))


def test_savings_plan_buys_only_on_first_trading_day():
    prices = make_prices(["2024-01-02", "2024-01-03", "2024-02-01", "2024-02-02"], [100] * 4)
    params = StrategyParams(backtest_start=date(2024, 1, 1), backtest_end=date(2024, 2, 28))

    result = baselines.savings_plan(prices, params)

    assert list(result.purchases.index) == list(pd.to_datetime(["2024-01-02", "2024-02-01"]))


def test_savings_plan_respects_backtest_start():
    prices = make_prices(["2023-12-01", "2024-01-02", "2024-02-01"], [100] * 3)
    params = StrategyParams(backtest_start=date(2024, 1, 1))

    result = baselines.savings_plan(prices, params)

    assert result.purchases.index[0] == pd.Timestamp("2024-01-02")


# ------------------------------------------------------- Kauf und Gebühr


def test_savings_plan_buys_at_open_minus_fee_and_spread():
    prices = make_prices(["2024-01-02", "2024-01-03"], opens=[100, 120])
    params = StrategyParams(
        monthly_savings=500, fee_per_order=1, spread_pct=0.001, backtest_start=date(2024, 1, 1)
    )

    result = baselines.savings_plan(prices, params)

    order_volume = 499 / 1.001  # (500 - Gebühr) / (1 + Spread) = 498.50 USD
    assert result.purchases["price"].iloc[0] == 100  # Open, nicht Close (101)
    assert result.purchases["units_bought"].iloc[0] == pytest.approx(order_volume / 100)
    # Depotwert am 03.01. = Anteile * Close 121
    assert result.daily["value"].iloc[-1] == pytest.approx(order_volume / 100 * 121)
    assert result.daily["invested"].iloc[-1] == 500
    assert result.daily["costs"].iloc[-1] == pytest.approx(500 - order_volume)


def test_savings_plan_uses_close_when_open_is_placeholder():
    prices = make_prices(["2024-01-02"], opens=[100], closes=[100])  # Open == Close

    result = baselines.savings_plan(prices, StrategyParams(backtest_start=date(2024, 1, 1)))

    assert result.purchases["price_source"].iloc[0] == "close"
    assert result.close_fallback_days == 1


def test_savings_plan_uses_close_when_open_is_missing():
    prices = make_prices(["2024-01-02"], opens=[float("nan")], closes=[105])

    result = baselines.savings_plan(prices, StrategyParams(backtest_start=date(2024, 1, 1)))

    assert result.purchases["price"].iloc[0] == 105


# ---------------------------------------------------------------- XIRR


def test_xirr_constant_price_without_fee_is_zero():
    trading_days = pd.bdate_range("2024-01-01", "2024-12-31")
    prices = make_prices(trading_days, opens=[100] * len(trading_days), closes=[100] * len(trading_days))
    prices["open"] = 100.0001  # echter Open-Wert (nicht gleich Close), Kurs praktisch konstant
    params = StrategyParams(fee_per_order=0, spread_pct=0, backtest_start=date(2024, 1, 1))

    result = baselines.savings_plan(prices, params)

    assert metrics.xirr(result.cashflows) == pytest.approx(0.0, abs=1e-4)


def test_xirr_one_year_ten_percent():
    cashflows = pd.Series({pd.Timestamp("2023-01-01"): -100.0, pd.Timestamp("2024-01-01"): 110.0})

    assert metrics.xirr(cashflows) == pytest.approx(0.10)


def test_xirr_solves_the_net_present_value_equation():
    cashflows = pd.Series(
        {
            pd.Timestamp("2020-01-01"): -500.0,
            pd.Timestamp("2020-07-01"): -500.0,
            pd.Timestamp("2021-03-15"): -500.0,
            pd.Timestamp("2022-01-01"): 1800.0,
        }
    )

    rate = metrics.xirr(cashflows)

    years = (cashflows.index - cashflows.index[0]).days / 365
    assert sum(cashflows / (1 + rate) ** years) == pytest.approx(0.0, abs=1e-6)


def test_xirr_with_loss_is_negative():
    cashflows = pd.Series({pd.Timestamp("2023-01-01"): -100.0, pd.Timestamp("2024-01-01"): 80.0})

    assert metrics.xirr(cashflows) == pytest.approx(-0.20)


def test_xirr_without_payout_is_nan():
    cashflows = pd.Series({pd.Timestamp("2023-01-01"): -100.0, pd.Timestamp("2024-01-01"): -100.0})

    assert pd.isna(metrics.xirr(cashflows))


# ---------------------------------------------------------- Drawdown


def test_max_drawdown():
    values = pd.Series([100, 120, 90, 130, 117])

    # größter Rückgang: 120 -> 90 = -25 % (130 -> 117 sind nur -10 %)
    assert metrics.max_drawdown(values) == pytest.approx(-0.25)


def test_savings_plan_metrics():
    prices = make_prices(["2024-01-02", "2024-02-01"], opens=[100, 100], closes=[100.5, 110])
    params = StrategyParams(
        monthly_savings=500, fee_per_order=1, spread_pct=0.001, backtest_start=date(2024, 1, 1)
    )

    result = metrics.savings_plan_metrics(baselines.savings_plan(prices, params))

    order_volume = 499 / 1.001
    units = 2 * order_volume / 100
    assert result.final_value == pytest.approx(units * 110)
    assert result.total_invested == 1000
    assert result.total_costs == pytest.approx(1000 - 2 * order_volume)
    assert result.profit == pytest.approx(units * 110 - 1000)
    assert result.number_of_purchases == 2
