"""Kennzahlen (SPEC 9.2): XIRR, max. Drawdown, Kennzahlen für Sparplan und Strategie."""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.optimize import brentq

from vix_ko.baselines import SavingsPlanResult
from vix_ko.strategy import EXIT_REASON_KNOCKOUT, StrategyResult

DAYS_PER_YEAR = 365.0

# Suchbereich für die XIRR-Rendite pro Jahr: -99 % bis +1000 %
XIRR_LOWER_BOUND = -0.99
XIRR_UPPER_BOUND = 10.0


def xirr(cashflows: pd.Series) -> float:
    """Geldgewichtete Rendite p. a. (wie XIRR in Excel).

    cashflows: Index = Datum, Wert = Betrag (Einzahlungen negativ, Auszahlungen/Endwert positiv).
    Gesucht ist der Zins r, bei dem gilt:
        Summe( Betrag_i / (1 + r) ** (Tage_i / 365) ) = 0
    mit Tage_i = Tage seit der ersten Zahlung. Gibt NaN zurück, wenn es keine Lösung gibt
    (z. B. nur Einzahlungen, keine Auszahlung).
    """
    cashflows = cashflows.sort_index()
    years = (cashflows.index - cashflows.index[0]).days.to_numpy() / DAYS_PER_YEAR
    amounts = cashflows.to_numpy(dtype=float)

    def net_present_value(rate: float) -> float:
        return float(np.sum(amounts / (1 + rate) ** years))

    lower_value = net_present_value(XIRR_LOWER_BOUND)
    upper_value = net_present_value(XIRR_UPPER_BOUND)
    if np.sign(lower_value) == np.sign(upper_value):
        return float("nan")  # keine Nullstelle im Suchbereich
    return brentq(net_present_value, XIRR_LOWER_BOUND, XIRR_UPPER_BOUND)


def max_drawdown(values: pd.Series) -> float:
    """Größter Rückgang vom bisherigen Höchststand, z. B. -0.25 = -25 %."""
    running_peak = values.cummax()
    return float((values / running_peak - 1).min())


@dataclass
class PortfolioMetrics:
    """Kennzahlen eines Depots (Brutto, Steuern folgen in Phase 8)."""

    final_value: float
    total_invested: float
    total_costs: float  # Ordergebühren + Spread
    profit: float
    xirr: float
    max_drawdown: float
    number_of_purchases: int


def portfolio_metrics(
    daily: pd.DataFrame, cashflows: pd.Series, number_of_purchases: int
) -> PortfolioMetrics:
    """Gemeinsame Kennzahlen; daily braucht die Spalten value, invested und costs."""
    final_value = float(daily["value"].iloc[-1])
    total_invested = float(daily["invested"].iloc[-1])
    return PortfolioMetrics(
        final_value=final_value,
        total_invested=total_invested,
        total_costs=float(daily["costs"].iloc[-1]),
        profit=final_value - total_invested,
        xirr=xirr(cashflows),
        max_drawdown=max_drawdown(daily["value"]),
        number_of_purchases=number_of_purchases,
    )


def savings_plan_metrics(result: SavingsPlanResult) -> PortfolioMetrics:
    return portfolio_metrics(result.daily, result.cashflows, len(result.purchases))


@dataclass
class StrategyMetrics:
    """Kennzahlen der KO-Strategie: Depot-Kennzahlen plus Zyklen, Tranchen, KOs."""

    portfolio: PortfolioMetrics
    number_of_cycles: int
    number_of_tranches: int
    number_of_knockouts: int
    cash_only_share: float  # Anteil der Handelstage ohne offene Tranche


def strategy_metrics(result: StrategyResult) -> StrategyMetrics:
    trades = result.trades
    number_of_tranches = len(trades)
    return StrategyMetrics(
        portfolio=portfolio_metrics(result.daily, result.cashflows, number_of_tranches),
        number_of_cycles=int((result.events["event"] == "Zyklus-Start").sum()),
        number_of_tranches=number_of_tranches,
        number_of_knockouts=(
            int((trades["exit_reason"] == EXIT_REASON_KNOCKOUT).sum()) if number_of_tranches else 0
        ),
        cash_only_share=float((result.daily["open_tranches"] == 0).mean()),
    )
