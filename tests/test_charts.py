"""Tests für die Rechen-Hilfen in charts.py."""

import pytest

from vix_ko import charts
from vix_ko.config import StrategyParams


def test_stage_levels_variant_a_are_measured_from_the_high():
    levels = charts.stage_drawdown_levels(StrategyParams(stage_variant="A"))

    assert levels == pytest.approx([-0.10, -0.20, -0.30])


def test_stage_levels_variant_b1_are_cumulative():
    levels = charts.stage_drawdown_levels(StrategyParams(stage_variant="B1"))

    # 0.9 -> 0.9*0.8 = 0.72 -> 0.72*0.7 = 0.504  => -10 % / -28 % / -49.6 % (SPEC 5.3: ca. -10/-28/-50)
    assert levels == pytest.approx([-0.10, -0.28, -0.496])
