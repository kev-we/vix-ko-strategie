"""Ordergebühren und Spread (SPEC 8). Gilt gleich für Sparplan und Strategie.

Je Order fallen an:  fee_per_order  +  spread_pct * Ordervolumen
Ordervolumen = Marktwert, der gekauft bzw. verkauft wird.
"""

from dataclasses import dataclass

from vix_ko.config import StrategyParams


@dataclass(frozen=True)
class OrderResult:
    """Ergebnis einer Order: Marktwert und die angefallenen Kosten."""

    order_volume: float  # Kauf: investierter Marktwert. Verkauf: verkaufter Marktwert.
    fee: float
    spread_cost: float
    cash_amount: float  # Kauf: gezahltes Geld. Verkauf: erhaltenes Geld.

    @property
    def total_costs(self) -> float:
        return self.fee + self.spread_cost


def buy_with_cash(cash_amount: float, params: StrategyParams) -> OrderResult:
    """Kauf für einen festen Geldbetrag (Kosten werden davon bezahlt).

    cash_amount = Volumen + Gebühr + Spread * Volumen
    =>  Volumen = (cash_amount - Gebühr) / (1 + Spread)
    Reicht der Betrag nicht einmal für die Gebühr, wird nichts gekauft.
    """
    if cash_amount <= params.fee_per_order:
        return OrderResult(order_volume=0.0, fee=0.0, spread_cost=0.0, cash_amount=0.0)
    order_volume = (cash_amount - params.fee_per_order) / (1 + params.spread_pct)
    return OrderResult(
        order_volume=order_volume,
        fee=params.fee_per_order,
        spread_cost=params.spread_pct * order_volume,
        cash_amount=cash_amount,
    )


def sell_for_value(market_value: float, params: StrategyParams) -> OrderResult:
    """Verkauf eines Marktwerts: Erlös = Marktwert - Gebühr - Spread * Marktwert (mindestens 0)."""
    spread_cost = params.spread_pct * market_value
    proceeds = max(market_value - params.fee_per_order - spread_cost, 0.0)
    return OrderResult(
        order_volume=market_value,
        fee=params.fee_per_order,
        spread_cost=spread_cost,
        cash_amount=proceeds,
    )
