"""Tests für die Backtest-Engine (strategy.py), Phase 5: Stufen A/B1, Ausstieg E4.

Alle Beispiele mit 52W-Hoch = 100, Hebel 3/5/10, ohne Kosten und ohne Finanzierung,
damit man die Zahlen im Kopf nachrechnen kann:
    Stufe 1 (A und B1): Schwelle 90
    Stufe 2 A: 80        B1: Auslösekurs Stufe 1 * 0.8
    Stufe 3 A: 70        B1: Auslösekurs Stufe 2 * 0.7
"""

from datetime import date

import pandas as pd
import pytest

from vix_ko import metrics
from vix_ko.config import StrategyParams
from vix_ko.strategy import run_backtest

START = date(2024, 1, 1)  # Montag


def make_params(**changes):
    defaults = dict(
        monthly_savings=1000.0,
        stage_variant="A",
        exit_rules=("E4",),
        vix_filter="none",
        fee_per_order=0.0,
        spread_pct=0.0,
        financing_rate=0.0,
        backtest_start=START,
    )
    defaults.update(changes)
    return StrategyParams(**defaults)


def make_market(days, rolling_high=100.0, start=START):
    """days: Liste von (open, high, low, close). 52W-Hoch konstant (bzw. als Liste)."""
    index = pd.bdate_range(start, periods=len(days))
    market = pd.DataFrame(days, columns=["open", "high", "low", "close"], index=index, dtype=float)
    market["rolling_high"] = rolling_high
    return market


CALM_DAY = (98, 99, 97, 98)  # löst nichts aus


def trade(result, stage):
    return result.trades.set_index("stage").loc[stage]


# ------------------------------------------------------------------- Ansparen


def test_without_drawdown_money_stays_cash():
    result = run_backtest(make_market([CALM_DAY] * 30), make_params())

    assert result.trades.empty
    assert result.daily["value"].iloc[-1] == 2000.0  # 2 Monate (Januar, Februar) à 1000
    assert result.daily["cash"].iloc[-1] == 2000.0


def test_deposit_on_first_trading_day_of_month():
    result = run_backtest(make_market([CALM_DAY] * 30), make_params())

    deposits = result.daily["invested"].diff().fillna(result.daily["invested"].iloc[0])
    deposit_days = deposits[deposits > 0].index
    assert list(deposit_days) == [pd.Timestamp("2024-01-01"), pd.Timestamp("2024-02-01")]


# ------------------------------------------------------------------- Einstieg


def test_stage_one_executes_at_threshold_like_a_limit_order():
    result = run_backtest(make_market([CALM_DAY, (95, 96, 89, 91)]), make_params())

    stage_one = trade(result, 1)
    assert stage_one["entry_price"] == 90.0  # Schwelle, nicht Open (95) oder Tief (89)
    assert stage_one["leverage"] == 3
    assert stage_one["cash_spent"] == 250.0  # 25 % von 1000


def test_gap_down_executes_at_open():
    result = run_backtest(make_market([CALM_DAY, (85, 86, 84, 85)]), make_params())

    assert trade(result, 1)["entry_price"] == 85.0  # Open liegt schon unter der Schwelle 90


def test_several_stages_on_one_day_with_tranche_sizes():
    # Kurslücke auf 75, Tief 69: Stufe 1, 2 und 3 am selben Tag
    result = run_backtest(make_market([CALM_DAY, (75, 76, 69, 72)]), make_params())

    assert list(result.trades["stage"]) == [1, 2, 3]
    assert list(result.trades["entry_price"]) == [75.0, 75.0, 70.0]  # min(Open, Schwelle)
    # 25 % von 1000 = 250, dann 50 % vom Rest 750 = 375, dann alles: 375
    assert list(result.trades["cash_spent"]) == [250.0, 375.0, 375.0]
    assert result.daily["cash"].iloc[-1] == 0.0


def test_variant_a_measures_stage_two_from_frozen_high():
    market = make_market([CALM_DAY, (95, 96, 89, 91), (85, 86, 79, 80)])

    result = run_backtest(market, make_params(stage_variant="A"))

    assert trade(result, 2)["entry_price"] == 80.0  # 100 * 0.8


def test_variant_b1_measures_stage_two_from_stage_one_entry():
    market = make_market([CALM_DAY, (95, 96, 89, 91), (85, 86, 79, 80), (75, 76, 71, 72)])

    result = run_backtest(market, make_params(stage_variant="B1"))

    # Stufe 2 bei B1: 90 * 0.8 = 72 -> am Tag mit Tief 79 noch nicht, erst bei Tief 71
    assert trade(result, 2)["entry_date"] == market.index[3]
    assert trade(result, 2)["entry_price"] == pytest.approx(72.0)


def test_each_stage_only_once_per_cycle():
    days = [CALM_DAY, (95, 96, 89, 91), (94, 97, 93, 96), (95, 96, 89, 91)]

    result = run_backtest(make_market(days), make_params())

    assert list(result.trades["stage"]) == [1]  # zweites Unterschreiten von 90 ohne Wirkung


def test_frozen_high_stays_fixed_while_rolling_high_moves():
    days = [CALM_DAY, (95, 96, 89, 91), (85, 86, 84, 85), (85, 86, 79, 80)]
    # Das rollierende Hoch sinkt (altes Hoch fällt aus dem Fenster), der Zyklus nicht
    market = make_market(days, rolling_high=[100.0, 100.0, 90.0, 90.0])

    result = run_backtest(market, make_params())

    assert trade(result, 2)["entry_price"] == 80.0  # weiter 100 * 0.8, nicht 90 * 0.8
    assert result.daily["frozen_high"].iloc[-1] == 100.0


# -------------------------------------------------------------- Ausstieg E4


def test_e4_sells_all_tranches_at_frozen_high_and_ends_cycle():
    days = [CALM_DAY, (95, 96, 89, 91), (95, 101, 94, 100)]

    result = run_backtest(make_market(days), make_params())

    stage_one = trade(result, 1)
    # 3x bei 90: Basispreis 60, Anzahl 250 / 30. Verkauf bei 100: Wert (100 - 60) * 250/30
    assert stage_one["exit_reason"] == "E4"
    assert stage_one["exit_price"] == 100.0
    assert stage_one["proceeds"] == pytest.approx(40 * 250 / 30)
    assert result.daily["in_cycle"].tolist() == [False, True, False]
    assert list(result.events["event"]) == ["Zyklus-Start", "Zyklus-Ende"]


def test_e4_gap_up_sells_at_open():
    days = [CALM_DAY, (95, 96, 89, 91), (103, 104, 102, 103)]

    result = run_backtest(make_market(days), make_params())

    assert trade(result, 1)["exit_price"] == 103.0


def test_new_cycle_after_reset():
    days = [CALM_DAY, (95, 96, 89, 91), (95, 101, 94, 100), (95, 96, 89, 91)]

    result = run_backtest(make_market(days), make_params())

    assert list(result.trades["cycle"]) == [1, 2]
    assert list(result.trades["stage"]) == [1, 1]  # alle Stufen wieder verfügbar


# ------------------------------------------------------------------ Knock-out


def test_knockout_closes_tranche_and_cycle_waits_for_high():
    # Stufe 2 erst bei -50 %, damit der KO der 3x-Tranche (Basispreis 60) sie nicht auslöst
    params = make_params(stage_drops=(0.10, 0.50, 0.60))
    days = [CALM_DAY, (95, 96, 89, 91), (65, 66, 59, 62), (80, 90, 79, 89), (95, 100, 94, 99)]

    result = run_backtest(make_market(days), params)

    stage_one = trade(result, 1)
    assert stage_one["exit_reason"] == "KO"
    assert stage_one["proceeds"] == 0.0
    assert stage_one["profit"] == -250.0
    # Nach dem KO läuft der Zyklus weiter, bis das eingefrorene Hoch erreicht ist
    assert result.daily["in_cycle"].tolist() == [False, True, True, True, False]
    assert metrics.strategy_metrics(result).number_of_knockouts == 1


def test_knockout_on_entry_day_is_checked():
    # 10x-Stufe 3 bei 70: Basispreis 63. Tief am selben Tag 62 -> sofort KO (vorsichtige Variante)
    result = run_backtest(make_market([CALM_DAY, (75, 76, 62, 72)]), make_params())

    assert trade(result, 3)["exit_reason"] == "KO"
    assert trade(result, 3)["exit_date"] == pd.Timestamp("2024-01-02")


# -------------------------------------------------------------------- Kosten


def test_costs_are_taken_from_stake():
    params = make_params(fee_per_order=1.0, spread_pct=0.001)
    days = [CALM_DAY, (95, 96, 89, 91), (95, 101, 94, 100)]

    result = run_backtest(make_market(days), params)

    stage_one = trade(result, 1)
    stake_after_costs = (250 - 1) / 1.001
    market_value_at_exit = 40 * stake_after_costs / 30
    expected_proceeds = market_value_at_exit - 1 - 0.001 * market_value_at_exit
    assert stage_one["cash_spent"] == 250.0
    assert stage_one["proceeds"] == pytest.approx(expected_proceeds)


# ---------------------------------------------------------- Ergebnis/Kennzahlen


def test_cashflows_and_metrics():
    days = [CALM_DAY, (95, 96, 89, 91), (95, 101, 94, 100)]

    result = run_backtest(make_market(days), make_params())
    strategy = metrics.strategy_metrics(result)

    assert result.cashflows.iloc[0] == -1000.0
    assert result.cashflows.iloc[-1] == pytest.approx(result.daily["value"].iloc[-1])
    assert strategy.number_of_cycles == 1
    assert strategy.number_of_tranches == 1
    assert strategy.cash_only_share == pytest.approx(2 / 3)  # Tag 1 und 3 ohne offene Tranche


# ------------------------------------------------------------ Parameter-Prüfung


@pytest.mark.parametrize(
    "changes",
    [dict(exit_rules=("E1",)), dict(vix_filter="Y2"), dict(regime_filter_entry=True)],
)
def test_not_yet_implemented_options_raise(changes):
    with pytest.raises(NotImplementedError):
        run_backtest(make_market([CALM_DAY]), make_params(**changes))


def test_stage_lists_must_have_same_length():
    with pytest.raises(ValueError):
        run_backtest(make_market([CALM_DAY]), make_params(tranche_shares=(0.5, 1.0)))
