"""Backtest-Engine der VIX-KO-Strategie (SPEC 5, 6, 7) als Zustandsautomat.

Phase 5: Stufen A und B1, ohne VIX-/Regime-Filter, Ausstieg E4.

Ablauf je Handelstag (Reihenfolge ist wichtig):
    1. Einzahlung (erster Handelstag im Monat)
    2. Knock-out-Prüfung aller offenen Tranchen (Tagestief <= Basispreis)
    3. Ausstiegsregeln (Phase 5: nur E4)
    4. Zyklus-Ende prüfen (keine offene Tranche und Tageshoch >= eingefrorenes Hoch)
    5. Einstiege (Stufen der Reihe nach; neue Tranchen sofort auf KO prüfen)
    6. Bewertung zum Schlusskurs
Ausstiege vor Einstiegen: Eine heute gekaufte Tranche wird nicht am selben Tag verkauft.
"""

from dataclasses import dataclass, field

import pandas as pd

from vix_ko import costs
from vix_ko.baselines import first_trading_days_of_month
from vix_ko.certificate import KnockOutCertificate
from vix_ko.config import StrategyParams

# Welche Optionen Phase 5 schon kann. Alles andere führt zu einer klaren Fehlermeldung.
SUPPORTED_EXIT_RULES = {"E4"}
SUPPORTED_VIX_FILTERS = {"none"}
SUPPORTED_STAGE_VARIANTS = {"A", "B1"}

EXIT_REASON_KNOCKOUT = "KO"
EXIT_REASON_FROZEN_HIGH = "E4"

# Spalten, die die Marktdaten für den Backtest haben müssen
REQUIRED_MARKET_COLUMNS = ["open", "high", "low", "close", "rolling_high"]


@dataclass
class Tranche:
    """Eine gekaufte Stufe = ein KO-Zertifikat plus Buchhaltung zu Kauf und Verkauf."""

    tranche_id: int
    cycle_number: int
    stage: int  # 1, 2 oder 3
    certificate: KnockOutCertificate
    cash_spent: float  # vom Cash abgebucht (inkl. Kosten)
    purchase_costs: float  # Gebühr + Spread beim Kauf
    exit_date: pd.Timestamp | None = None
    exit_price: float | None = None  # S&P-Kurs beim Verkauf (bei KO: Basispreis)
    proceeds: float = 0.0  # aufs Cash gebucht (nach Kosten)
    sale_costs: float = 0.0
    exit_reason: str | None = None

    @property
    def is_open(self) -> bool:
        return self.exit_reason is None


@dataclass
class Cycle:
    """Ein Zyklus: beginnt mit Stufe 1, endet mit dem Reset (SPEC 5.2)."""

    cycle_number: int
    start_date: pd.Timestamp
    frozen_high: float
    # Auslösekurs je Stufe (Index 0 = Stufe 1). Jede Stufe nur einmal pro Zyklus.
    entry_prices: dict[int, float] = field(default_factory=dict)


@dataclass
class StrategyResult:
    daily: pd.DataFrame  # je Handelstag: cash, certificates_value, value, invested, costs, ...
    trades: pd.DataFrame  # je Tranche: Kauf, Verkauf, Grund, Ergebnis
    events: pd.DataFrame  # Zyklus-Start, Zyklus-Ende, Stufe ohne Cash
    cashflows: pd.Series  # für XIRR: Einzahlungen negativ, Endwert positiv


def validate_params(params: StrategyParams) -> None:
    """Prüft, ob der Parametersatz in dieser Phase schon unterstützt wird."""
    stage_count = len(params.stage_drops)
    if not (len(params.tranche_shares) == len(params.leverage_set) == stage_count):
        raise ValueError("stage_drops, tranche_shares und leverage_set brauchen gleich viele Stufen.")
    if params.stage_variant not in SUPPORTED_STAGE_VARIANTS:
        raise ValueError(f"Unbekannte Stufen-Variante: {params.stage_variant}")
    unsupported_rules = set(params.exit_rules) - SUPPORTED_EXIT_RULES
    if unsupported_rules:
        raise NotImplementedError(
            f"Ausstiegsregeln {sorted(unsupported_rules)} folgen in Phase 7. Derzeit nur E4."
        )
    if params.vix_filter not in SUPPORTED_VIX_FILTERS:
        raise NotImplementedError(f"VIX-Filter {params.vix_filter} folgt in Phase 6.")
    if params.regime_filter_entry:
        raise NotImplementedError("Regime-Filter folgt in Phase 6.")


class Backtest:
    """Führt die Strategie Tag für Tag aus. Benutzung: Backtest(market, params).run()"""

    def __init__(self, market: pd.DataFrame, params: StrategyParams):
        """market: S&P-500-Tagesdaten mit open/high/low/close und rolling_high (ohne Tag t).

        rolling_high muss auf der GANZEN Historie berechnet sein; hier wird nur
        auf den Backtest-Zeitraum zugeschnitten.
        """
        validate_params(params)
        missing = set(REQUIRED_MARKET_COLUMNS) - set(market.columns)
        if missing:
            raise ValueError(f"Marktdaten ohne Spalten {sorted(missing)}")
        start = pd.Timestamp(params.backtest_start)
        end = pd.Timestamp(params.backtest_end) if params.backtest_end else None
        self.market = market.loc[start:end, REQUIRED_MARKET_COLUMNS]
        if self.market.empty:
            raise ValueError("Keine S&P-500-Kurse im gewählten Zeitraum.")
        self.params = params

        # Zustand
        self.cash = 0.0
        self.total_invested = 0.0
        self.total_costs = 0.0
        self.tranches: list[Tranche] = []
        self.cycle: Cycle | None = None
        self.cycle_count = 0

        # Protokoll
        self.events: list[dict] = []
        self.daily_rows: list[dict] = []

    # ------------------------------------------------------------------ Ablauf

    def run(self) -> StrategyResult:
        deposit_days = set(first_trading_days_of_month(self.market.index))
        for day, prices in self.market.iterrows():
            if day in deposit_days:
                self._deposit()
            self._check_knockouts(day, prices)
            self._apply_exit_rules(day, prices)
            self._check_cycle_end(day, prices)
            self._process_entries(day, prices)
            self._record_day(day, prices)
        return self._build_result()

    @property
    def open_tranches(self) -> list[Tranche]:
        return [tranche for tranche in self.tranches if tranche.is_open]

    # ------------------------------------------------------------ 1. Einzahlung

    def _deposit(self) -> None:
        self.cash += self.params.monthly_savings
        self.total_invested += self.params.monthly_savings

    # ----------------------------------------------------------- 2. Knock-out

    def _check_knockouts(self, day: pd.Timestamp, prices: pd.Series) -> None:
        for tranche in self.open_tranches:
            if tranche.certificate.check_knockout(day, prices["low"]):
                self._close_by_knockout(tranche, day)

    def _close_by_knockout(self, tranche: Tranche, day: pd.Timestamp) -> None:
        """KO: Zertifikat wertlos, kein Verkauf, keine Verkaufskosten."""
        tranche.exit_date = day
        tranche.exit_price = tranche.certificate.base_price(day)
        tranche.proceeds = 0.0
        tranche.exit_reason = EXIT_REASON_KNOCKOUT

    # --------------------------------------------------------- 3. Ausstiege

    def _apply_exit_rules(self, day: pd.Timestamp, prices: pd.Series) -> None:
        if self.cycle is None or not self.open_tranches:
            return
        frozen_high = self.cycle.frozen_high
        if "E4" in self.params.exit_rules and prices["high"] >= frozen_high:
            # E4: alle Tranchen verkaufen, sobald das eingefrorene Hoch erreicht ist.
            # Öffnet der Markt schon darüber (Kurslücke), wird zum Open verkauft.
            exit_price = max(prices["open"], frozen_high)
            for tranche in self.open_tranches:
                self._sell(tranche, day, exit_price, EXIT_REASON_FROZEN_HIGH)

    def _sell(self, tranche: Tranche, day: pd.Timestamp, exit_price: float, reason: str) -> None:
        market_value = tranche.certificate.value(exit_price, day)
        order = costs.sell_for_value(market_value, self.params)
        self.cash += order.cash_amount
        self.total_costs += order.total_costs
        tranche.exit_date = day
        tranche.exit_price = exit_price
        tranche.proceeds = order.cash_amount
        tranche.sale_costs = order.total_costs
        tranche.exit_reason = reason

    # -------------------------------------------------------- 4. Zyklus-Ende

    def _check_cycle_end(self, day: pd.Timestamp, prices: pd.Series) -> None:
        """Reset: keine offene Tranche mehr UND Tageshoch >= eingefrorenes Hoch (SPEC 5.2)."""
        if self.cycle is None or self.open_tranches:
            return
        if prices["high"] >= self.cycle.frozen_high:
            self._log_event(day, "Zyklus-Ende", f"Hoch {self.cycle.frozen_high:,.2f} wieder erreicht")
            self.cycle = None

    # ----------------------------------------------------------- 5. Einstiege

    def _process_entries(self, day: pd.Timestamp, prices: pd.Series) -> None:
        if self.cycle is None:
            rolling_high = prices["rolling_high"]
            if pd.isna(rolling_high):
                return  # noch kein volles 52W-Fenster
            first_threshold = rolling_high * (1 - self.params.stage_drops[0])
            if prices["low"] > first_threshold:
                return
            self._start_cycle(day, rolling_high)

        # Stufen der Reihe nach: Stufe k kann erst nach Stufe k-1 auslösen.
        # So werden übersprungene Stufen (Kurslücke) am selben Tag nacheinander abgearbeitet.
        for stage_index in range(len(self.params.stage_drops)):
            if stage_index in self.cycle.entry_prices:
                continue  # schon ausgelöst in diesem Zyklus
            threshold = self.stage_threshold(stage_index)
            if prices["low"] > threshold:
                break  # Stufe nicht erreicht -> tiefere Stufen erst recht nicht
            # Limit-Order: Ausführung zur Schwelle, bei Kurslücke nach unten zum Open
            entry_price = min(prices["open"], threshold)
            self._buy_stage(day, prices, stage_index, entry_price)

    def _start_cycle(self, day: pd.Timestamp, rolling_high: float) -> None:
        self.cycle_count += 1
        self.cycle = Cycle(cycle_number=self.cycle_count, start_date=day, frozen_high=rolling_high)
        self._log_event(day, "Zyklus-Start", f"Eingefrorenes Hoch {rolling_high:,.2f}")

    def stage_threshold(self, stage_index: int) -> float:
        """Auslöseschwelle einer Stufe im laufenden Zyklus (SPEC 5.3).

        Stufe 1: eingefrorenes Hoch * (1 - Fall 1) (= rollierendes Hoch am Starttag)
        A:  jede Stufe vom eingefrorenen Hoch
        B1: jede weitere Stufe vom Auslösekurs der vorherigen Stufe
        """
        drop = self.params.stage_drops[stage_index]
        if stage_index == 0 or self.params.stage_variant == "A":
            return self.cycle.frozen_high * (1 - drop)
        return self.cycle.entry_prices[stage_index - 1] * (1 - drop)

    def _buy_stage(
        self, day: pd.Timestamp, prices: pd.Series, stage_index: int, entry_price: float
    ) -> None:
        self.cycle.entry_prices[stage_index] = entry_price
        stage = stage_index + 1
        stake = self.cash * self.params.tranche_shares[stage_index]
        order = costs.buy_with_cash(stake, self.params)
        if order.order_volume <= 0:
            self._log_event(day, "Stufe ohne Cash", f"Stufe {stage}: kein Cash verfügbar")
            return

        certificate = KnockOutCertificate.buy(
            day, entry_price, self.params.leverage_set[stage_index],
            order.order_volume, self.params.financing_rate,
        )
        self.cash -= stake
        self.total_costs += order.total_costs
        tranche = Tranche(
            tranche_id=len(self.tranches) + 1,
            cycle_number=self.cycle.cycle_number,
            stage=stage,
            certificate=certificate,
            cash_spent=stake,
            purchase_costs=order.total_costs,
        )
        self.tranches.append(tranche)
        # Vorsichtig: Das Tagestief des Kauftags kann nach dem Kauf gelegen haben.
        if certificate.check_knockout(day, prices["low"]):
            self._close_by_knockout(tranche, day)

    # --------------------------------------------------------- 6. Bewertung

    def _record_day(self, day: pd.Timestamp, prices: pd.Series) -> None:
        certificates_value = sum(
            tranche.certificate.value(prices["close"], day) for tranche in self.open_tranches
        )
        self.daily_rows.append(
            {
                "date": day,
                "cash": self.cash,
                "certificates_value": certificates_value,
                "value": self.cash + certificates_value,
                "invested": self.total_invested,
                "costs": self.total_costs,
                "open_tranches": len(self.open_tranches),
                "in_cycle": self.cycle is not None,
                "frozen_high": self.cycle.frozen_high if self.cycle else float("nan"),
            }
        )

    # ------------------------------------------------------------- Ergebnis

    def _log_event(self, day: pd.Timestamp, event: str, detail: str) -> None:
        cycle_number = self.cycle.cycle_number if self.cycle else self.cycle_count
        self.events.append({"date": day, "cycle": cycle_number, "event": event, "detail": detail})

    def _build_result(self) -> StrategyResult:
        daily = pd.DataFrame(self.daily_rows).set_index("date")
        last_day = daily.index[-1]

        trade_rows = []
        for tranche in self.tranches:
            certificate = tranche.certificate
            end_day = tranche.exit_date if tranche.exit_date is not None else last_day
            open_value = (
                certificate.value(self.market.at[last_day, "close"], last_day)
                if tranche.is_open else 0.0
            )
            trade_rows.append(
                {
                    "tranche": tranche.tranche_id,
                    "cycle": tranche.cycle_number,
                    "stage": tranche.stage,
                    "leverage": certificate.leverage,
                    "entry_date": certificate.entry_date,
                    "entry_price": certificate.entry_price,
                    "base_price_at_entry": certificate.initial_base_price,
                    "cash_spent": tranche.cash_spent,
                    "exit_date": tranche.exit_date,
                    "exit_price": tranche.exit_price,
                    "proceeds": tranche.proceeds,
                    "open_value": open_value,  # Wert offener Tranchen am letzten Tag
                    "profit": tranche.proceeds + open_value - tranche.cash_spent,
                    "exit_reason": tranche.exit_reason or "offen",
                    "holding_days": (end_day - certificate.entry_date).days,
                }
            )
        trades = pd.DataFrame(trade_rows)
        events = pd.DataFrame(self.events, columns=["date", "cycle", "event", "detail"])

        # XIRR: Einzahlungen negativ; Endwert (Cash + offene Zertifikate zum Schlusskurs) positiv
        deposits = daily["invested"].diff().fillna(daily["invested"].iloc[0])
        cashflows = -deposits[deposits > 0]
        cashflows = pd.concat([cashflows, pd.Series({last_day: daily["value"].iloc[-1]})])
        cashflows = cashflows.groupby(level=0).sum()

        return StrategyResult(daily=daily, trades=trades, events=events, cashflows=cashflows)


def run_backtest(market: pd.DataFrame, params: StrategyParams) -> StrategyResult:
    """Kurzform: Backtest(market, params).run()"""
    return Backtest(market, params).run()
