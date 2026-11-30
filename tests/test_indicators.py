"""Tests für indicators.py – kleine Zahlenbeispiele, die man von Hand nachrechnen kann."""

import math

import pandas as pd
import pytest

from vix_ko import indicators
from vix_ko.config import StrategyParams


def series(values, start="2024-01-01"):
    """Hilfsfunktion: Zeitreihe mit Werktagen als Index."""
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)), dtype=float)


# ------------------------------------------------------------- 52W-Hoch


def test_rolling_high_excludes_today():
    daily_high = series([10, 12, 11, 15, 9])

    result = indicators.rolling_high(daily_high, window_days=2)

    # Tag 3 (Index 2): Fenster = Tag 1 und 2 -> max(10, 12) = 12, nicht 11 von heute
    # Tag 4 (Index 3): Fenster = Tag 2 und 3 -> max(12, 11) = 12, das heutige 15 zählt noch nicht
    # Tag 5 (Index 4): Fenster = Tag 3 und 4 -> max(11, 15) = 15
    assert result.tolist()[2:] == [12, 12, 15]


def test_rolling_high_needs_full_window():
    result = indicators.rolling_high(series([10, 12, 11]), window_days=2)

    # Tag 1: kein Vortag, Tag 2: nur 1 Vortag -> noch kein volles Fenster
    assert math.isnan(result.iloc[0])
    assert math.isnan(result.iloc[1])


def test_rolling_high_window_drops_old_values():
    daily_high = series([100, 50, 50, 50])

    result = indicators.rolling_high(daily_high, window_days=2)

    # An Tag 4 liegt das Hoch von 100 (Tag 1) außerhalb des 2-Tage-Fensters
    assert result.iloc[3] == 50


# ------------------------------------------------------------- Drawdown


def test_drawdown():
    result = indicators.drawdown(series([90, 100, 110]), series([100, 100, 100]))

    assert result.tolist() == pytest.approx([-0.10, 0.0, 0.10])


# ---------------------------------------------------------------- SMA


def test_simple_moving_average():
    result = indicators.simple_moving_average(series([10, 20, 30, 40]), window_days=2)

    assert math.isnan(result.iloc[0])
    assert result.tolist()[1:] == [15, 25, 35]  # inkl. Tag t


# -------------------------------------------------------------- Regime


def test_regime_z_score_by_hand():
    # VIX = 10 konstant, VIXEQ so gewählt, dass ratio = 1, 2, 3
    vix_close = series([10, 10, 10])
    vixeq_close = series([10, 20, 30])

    result = indicators.regime_z_score(vixeq_close, vix_close, window_days=3)

    # ratio = 1, 2, 3 -> Mittelwert 2, Standardabweichung (Stichprobe) 1 -> z am Tag 3 = (3-2)/1 = 1
    assert result["regime_ratio"].tolist() == [1, 2, 3]
    assert result["regime_z"].iloc[-1] == pytest.approx(1.0)


def test_regime_z_score_uses_only_days_with_both_values():
    vix_close = series([10, 10, 10])
    vixeq_close = series([10, 20, 30]).iloc[1:]  # VIXEQ fehlt am ersten Tag

    result = indicators.regime_z_score(vixeq_close, vix_close, window_days=2)

    assert len(result) == 2


@pytest.mark.parametrize(
    "z_value, expected_regime",
    [
        (-1.5, "concentration"),
        (-1.0, "normal"),  # Grenze gehört zum oberen Regime
        (0.0, "normal"),
        (0.5, "elevated"),
        (0.99, "elevated"),
        (1.0, "dispersion"),
        (1.5, "systemic"),
        (4.0, "systemic"),
        (float("nan"), "unknown"),
    ],
)
def test_classify_regime_boundaries(z_value, expected_regime):
    result = indicators.classify_regime(series([z_value]), StrategyParams())

    assert result.iloc[0] == expected_regime


def test_classify_regime_uses_params():
    params = StrategyParams(regime_systemic_from=2.0)

    result = indicators.classify_regime(series([1.7]), params)

    assert result.iloc[0] == "dispersion"  # 1.7 liegt jetzt unter der Grenze 2.0


# --------------------------------------------------- compute_indicators


def make_prices(closes, start="2024-01-01"):
    close = series(closes, start)
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close})


def test_compute_indicators_columns_and_unknown_regime_without_vixeq():
    sp500 = make_prices([100, 101, 102, 103])
    vix = make_prices([20, 21, 22, 23])
    empty_vixeq = pd.DataFrame(columns=["open", "high", "low", "close"], dtype=float)
    params = StrategyParams(high_window_days=2, vix_sma_days=2, regime_window_days=2)

    result = indicators.compute_indicators(sp500, vix, empty_vixeq, params)

    assert list(result.index) == list(sp500.index)
    # 52W-Hoch an Tag 3 = max(Hoch Tag 1, Tag 2) = max(101, 102) = 102
    assert result["rolling_high"].iloc[2] == 102
    assert result["drawdown_low"].iloc[2] == pytest.approx(101 / 102 - 1)
    assert result["vix_sma"].iloc[1] == pytest.approx(20.5)
    assert (result["regime"] == "unknown").all()


def test_compute_indicators_aligns_vix_to_sp500_days():
    sp500 = make_prices([100, 101, 102])
    vix = make_prices([20, 21])  # VIX fehlt am letzten S&P-Tag
    empty_vixeq = pd.DataFrame(columns=["open", "high", "low", "close"], dtype=float)

    result = indicators.compute_indicators(sp500, vix, empty_vixeq, StrategyParams())

    assert math.isnan(result["vix_close"].iloc[-1])
