"""Vergleichs-Strategien (SPEC 9.1). Bisher: Sparplan.

Sparplan: Am ersten Handelstag jedes Monats wird monthly_savings in ^SP500TR investiert
(abzüglich Ordergebühr und Spread, siehe costs.py) und nie verkauft.
"""

from dataclasses import dataclass

import pandas as pd

from vix_ko import costs
from vix_ko.config import StrategyParams


@dataclass
class SavingsPlanResult:
    """Ergebnis des Sparplans."""

    daily: pd.DataFrame  # je Handelstag: units, invested, costs, value
    purchases: pd.DataFrame  # je Kauf: price, price_source, payment, fee, spread_cost, units_bought
    cashflows: pd.Series  # Zahlungsströme für XIRR: Einzahlungen negativ, Endwert positiv
    close_fallback_days: int  # Käufe, bei denen statt Open der Close genommen wurde


def first_trading_days_of_month(trading_days: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Erster Handelstag jedes Kalendermonats (aus den tatsächlich vorhandenen Handelstagen)."""
    days = pd.Series(trading_days, index=trading_days)
    first_days = days.groupby(trading_days.to_period("M")).min()
    return pd.DatetimeIndex(first_days.to_numpy())


def purchase_price(prices: pd.DataFrame, day: pd.Timestamp) -> tuple[float, str]:
    """Kaufkurs an einem Tag: Open; falls Open fehlt oder gleich Close ist (Platzhalter), Close."""
    open_price = prices.at[day, "open"]
    close_price = prices.at[day, "close"]
    if pd.isna(open_price) or open_price == close_price:
        return close_price, "close"
    return open_price, "open"


def savings_plan(total_return_prices: pd.DataFrame, params: StrategyParams) -> SavingsPlanResult:
    """Simuliert den Sparplan im Zeitraum params.backtest_start bis params.backtest_end.

    total_return_prices: Tageskurse von ^SP500TR (Spalten open/high/low/close).
    """
    start = pd.Timestamp(params.backtest_start)
    end = pd.Timestamp(params.backtest_end) if params.backtest_end else None
    prices = total_return_prices.loc[start:end]
    if prices.empty:
        raise ValueError("Keine ^SP500TR-Kurse im gewählten Zeitraum.")

    purchase_rows = []
    for day in first_trading_days_of_month(prices.index):
        price, price_source = purchase_price(prices, day)
        order = costs.buy_with_cash(params.monthly_savings, params)
        purchase_rows.append(
            {
                "date": day,
                "price": price,
                "price_source": price_source,
                "payment": params.monthly_savings,
                "fee": order.fee,
                "spread_cost": order.spread_cost,
                "units_bought": order.order_volume / price,
            }
        )
    purchases = pd.DataFrame(purchase_rows).set_index("date")

    # Tageswerte: Käufe auf alle Handelstage verteilen und aufsummieren
    daily = pd.DataFrame(index=prices.index)
    daily["units"] = purchases["units_bought"].reindex(prices.index, fill_value=0).cumsum()
    daily["invested"] = purchases["payment"].reindex(prices.index, fill_value=0).cumsum()
    order_costs = purchases["fee"] + purchases["spread_cost"]
    daily["costs"] = order_costs.reindex(prices.index, fill_value=0).cumsum()
    daily["value"] = daily["units"] * prices["close"]

    # Für XIRR: jede Rate ist eine Auszahlung (negativ), der Endwert ein fiktiver Verkauf (positiv)
    cashflows = -purchases["payment"]
    final_day = prices.index[-1]
    cashflows = pd.concat([cashflows, pd.Series({final_day: daily["value"].iloc[-1]})])
    cashflows = cashflows.groupby(level=0).sum()  # falls Kauf am letzten Tag: zusammenfassen

    return SavingsPlanResult(
        daily=daily,
        purchases=purchases,
        cashflows=cashflows,
        close_fallback_days=int((purchases["price_source"] == "close").sum()),
    )
