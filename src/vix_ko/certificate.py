"""Modell eines Turbo-/KO-Zertifikats (Long) auf den S&P 500 (SPEC 6).

Vereinfachungen (SPEC 13):
- Barriere = Basispreis (bei Index-KOs üblich)
- Bezugsverhältnis wird ignoriert (die Anzahl 'units' deckt das ab)
- Fester Finanzierungssatz, der Basispreis steigt täglich mit (1 + Satz) ** (Kalendertage / 365)
- Beim Knock-out ist das Zertifikat wertlos (kein Restwert)
"""

from dataclasses import dataclass

import pandas as pd

DAYS_PER_YEAR = 365.0


@dataclass
class KnockOutCertificate:
    """Eine Tranche: ein KO-Zertifikat, gekauft an entry_date zum Kurs entry_price."""

    entry_date: pd.Timestamp
    entry_price: float  # S0: Kurs des S&P 500 beim Kauf
    leverage: float  # L: Hebel beim Kauf
    units: float  # Anzahl Zertifikate (bzw. Index-Einheiten)
    financing_rate: float  # Finanzierungssatz p. a., z. B. 0.0745
    knockout_date: pd.Timestamp | None = None  # gesetzt, sobald das Zertifikat ausgeknockt ist

    @classmethod
    def buy(
        cls,
        entry_date: pd.Timestamp,
        entry_price: float,
        leverage: float,
        stake_after_costs: float,
        financing_rate: float,
    ) -> "KnockOutCertificate":
        """Kauft ein Zertifikat für stake_after_costs (Einsatz nach Gebühr und Spread)."""
        if leverage <= 1:
            raise ValueError(f"Hebel muss größer als 1 sein, ist aber {leverage}.")
        initial_base_price = entry_price * (1 - 1 / leverage)
        units = stake_after_costs / (entry_price - initial_base_price)
        return cls(
            entry_date=pd.Timestamp(entry_date),
            entry_price=entry_price,
            leverage=leverage,
            units=units,
            financing_rate=financing_rate,
        )

    # ---------------------------------------------------------------- Basispreis

    @property
    def initial_base_price(self) -> float:
        """B0 = S0 * (1 - 1/L). Beispiel: S0 = 100, L = 5 -> B0 = 80."""
        return self.entry_price * (1 - 1 / self.leverage)

    def base_price(self, on_date: pd.Timestamp) -> float:
        """Basispreis an einem Tag: wächst mit dem Finanzierungssatz (Kalendertage seit Kauf)."""
        calendar_days = (pd.Timestamp(on_date) - self.entry_date).days
        return self.initial_base_price * (1 + self.financing_rate) ** (calendar_days / DAYS_PER_YEAR)

    # ------------------------------------------------------------- Knock-out

    @property
    def is_knocked_out(self) -> bool:
        return self.knockout_date is not None

    def check_knockout(self, on_date: pd.Timestamp, day_low: float) -> bool:
        """Prüft, ob das Tagestief den Basispreis erreicht hat (SPEC 6).

        Gibt True zurück, wenn das Zertifikat an DIESEM Tag ausgeknockt wurde.
        Ein bereits ausgeknocktes Zertifikat bleibt es (gibt dann False zurück).
        """
        if self.is_knocked_out:
            return False
        if day_low <= self.base_price(on_date):
            self.knockout_date = pd.Timestamp(on_date)
            return True
        return False

    # ----------------------------------------------------------- Wert und Hebel

    def value(self, price: float, on_date: pd.Timestamp) -> float:
        """Wert aller Zertifikate: units * max(Kurs - Basispreis, 0); nach Knock-out 0."""
        if self.is_knocked_out:
            return 0.0
        return self.units * max(price - self.base_price(on_date), 0.0)

    def effective_leverage(self, price: float, on_date: pd.Timestamp) -> float:
        """Aktueller Hebel = Kurs / (Kurs - Basispreis). Unendlich, wenn Kurs <= Basispreis."""
        distance = price - self.base_price(on_date)
        if self.is_knocked_out or distance <= 0:
            return float("inf")
        return price / distance


def value_history(certificate: KnockOutCertificate, prices: pd.DataFrame) -> pd.DataFrame:
    """Verfolgt ein Zertifikat Tag für Tag ab dem Kaufdatum (Spalten low und close nötig).

    Reihenfolge je Tag (SPEC 6): zuerst Knock-out-Prüfung mit dem Tagestief,
    dann Bewertung zum Schlusskurs. Achtung: verändert certificate (setzt knockout_date).
    """
    rows = []
    for day, day_prices in prices.loc[certificate.entry_date :].iterrows():
        knocked_out_today = certificate.check_knockout(day, day_prices["low"])
        rows.append(
            {
                "date": day,
                "underlying_close": day_prices["close"],
                "base_price": certificate.base_price(day),
                "value": certificate.value(day_prices["close"], day),
                "effective_leverage": certificate.effective_leverage(day_prices["close"], day),
                "knocked_out_today": knocked_out_today,
            }
        )
    return pd.DataFrame(rows).set_index("date")
