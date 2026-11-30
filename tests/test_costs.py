"""Tests für costs.py – Ordergebühr und Spread (SPEC 8)."""

import pytest

from vix_ko import costs
from vix_ko.config import StrategyParams

PARAMS = StrategyParams(fee_per_order=1.0, spread_pct=0.001)


def test_buy_with_cash_costs_add_up_to_payment():
    order = costs.buy_with_cash(500.0, PARAMS)

    assert order.order_volume == pytest.approx(499 / 1.001)
    assert order.spread_cost == pytest.approx(0.001 * order.order_volume)
    # Gezahlt = Volumen + Gebühr + Spread (nichts geht verloren oder kommt dazu)
    assert order.order_volume + order.fee + order.spread_cost == pytest.approx(500.0)
    assert order.total_costs == pytest.approx(500.0 - order.order_volume)


def test_buy_with_cash_below_fee_buys_nothing():
    order = costs.buy_with_cash(0.5, PARAMS)

    assert order.order_volume == 0
    assert order.total_costs == 0


def test_sell_for_value():
    order = costs.sell_for_value(1000.0, PARAMS)

    assert order.spread_cost == pytest.approx(1.0)  # 0.1 % von 1000
    assert order.cash_amount == pytest.approx(1000.0 - 1.0 - 1.0)


def test_sell_for_tiny_value_never_negative():
    assert costs.sell_for_value(0.5, PARAMS).cash_amount == 0


def test_without_costs_volume_equals_cash():
    free = StrategyParams(fee_per_order=0.0, spread_pct=0.0)

    assert costs.buy_with_cash(500.0, free).order_volume == 500.0
    assert costs.sell_for_value(500.0, free).cash_amount == 500.0
