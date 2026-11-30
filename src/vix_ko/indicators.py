"""Indikatoren: 52W-Hoch, Drawdown, VIX-SMA, Regime (SPEC 5.2, 5.4, 5.5).

Grundregel (kein Look-ahead): Jeder Wert an Tag t nutzt nur Daten bis einschließlich t.
Das 52W-Hoch nutzt sogar nur Daten bis t-1 (SPEC 5.2).
"""

import numpy as np
import pandas as pd

from vix_ko.config import StrategyParams

REGIME_UNKNOWN = "unknown"
# Reihenfolge von niedrigem zu hohem z-Wert (passend zu den Grenzen in StrategyParams).
# Niedriger z-Wert = VIXEQ/VIX gefallen = Einzelwerte bewegen sich gemeinsam = Krise.
REGIME_LABELS = ("systemic", "elevated", "normal", "dispersion")


def rolling_high(daily_high: pd.Series, window_days: int) -> pd.Series:
    """Höchstes Tageshoch der letzten window_days Handelstage OHNE Tag t.

    shift(1) verschiebt die Reihe um einen Tag: An Tag t steht dann das Hoch von t-1.
    Erst wenn ein volles Fenster vorliegt, gibt es einen Wert (sonst NaN).
    """
    return daily_high.shift(1).rolling(window_days, min_periods=window_days).max()


def drawdown(price: pd.Series, reference_high: pd.Series) -> pd.Series:
    """Abstand zum Referenz-Hoch als Anteil, z. B. -0.12 = 12 % unter dem Hoch."""
    return price / reference_high - 1


def simple_moving_average(values: pd.Series, window_days: int) -> pd.Series:
    """Einfacher gleitender Durchschnitt der letzten window_days Werte inkl. Tag t."""
    return values.rolling(window_days, min_periods=window_days).mean()


def regime_z_score(vixeq_close: pd.Series, vix_close: pd.Series, window_days: int) -> pd.DataFrame:
    """Verhältnis VIXEQ/VIX und dessen z-Wert über window_days Handelstage (SPEC 5.5).

    ratio_t = VIXEQ_t / VIX_t
    z_t     = (ratio_t - Mittelwert der letzten window_days ratios) / deren Standardabweichung
    Nur Tage, an denen beide Kurse vorliegen, werden verwendet.
    """
    ratio = (vixeq_close / vix_close).dropna()
    rolling_mean = ratio.rolling(window_days, min_periods=window_days).mean()
    rolling_std = ratio.rolling(window_days, min_periods=window_days).std()
    z_score = (ratio - rolling_mean) / rolling_std
    return pd.DataFrame({"regime_ratio": ratio, "regime_z": z_score})


def classify_regime(z_score: pd.Series, params: StrategyParams) -> pd.Series:
    """Ordnet jeden z-Wert einem Regime zu (ungeglättet). Fehlender z-Wert -> "unknown".

    Grenzen (Default):  z < -1.5 systemic | -1.5 <= z < -1.0 elevated |
    -1.0 <= z < 1.0 normal | z >= 1.0 dispersion
    """
    bin_edges = [
        -np.inf,
        params.regime_systemic_below,
        params.regime_elevated_below,
        params.regime_dispersion_from,
        np.inf,
    ]
    # right=False: Intervalle sind links geschlossen, z. B. [-1.5, -1.0) -> -1.5 gehört zu "elevated"
    regimes = pd.cut(z_score, bins=bin_edges, labels=REGIME_LABELS, right=False)
    return regimes.astype(object).where(regimes.notna(), REGIME_UNKNOWN)


def confirm_regime(raw_regime: pd.Series, confirm_days: int) -> pd.Series:
    """Glättung: Ein neues Regime gilt erst, wenn es confirm_days Handelstage in Folge besteht.

    Bis dahin bleibt das zuletzt bestätigte Regime gültig. Am Anfang (noch nichts bestätigt)
    ist das Regime "unknown". Es werden nur Tage bis einschließlich t verwendet.

    Beispiel mit confirm_days = 3:
        roh:        normal normal normal systemic systemic systemic normal
        bestätigt:  unknown unknown normal normal normal  systemic systemic
    """
    # 1. Jede neue Serie gleicher Werte bekommt eine neue Nummer
    #    (True, wenn sich der Wert gegenüber dem Vortag ändert; cumsum zählt die Wechsel).
    run_number = (raw_regime != raw_regime.shift()).cumsum()
    # 2. Der wievielte Tag seiner Serie ist jeder Tag? (1, 2, 3, ...)
    day_in_run = raw_regime.groupby(run_number).cumcount() + 1
    # 3. Ab Tag confirm_days gilt der neue Wert, davor bleibt der letzte bestätigte Wert stehen.
    confirmed = raw_regime.where(day_in_run >= confirm_days)
    return confirmed.ffill().fillna(REGIME_UNKNOWN)


def compute_indicators(
    sp500: pd.DataFrame, vix: pd.DataFrame, vixeq: pd.DataFrame, params: StrategyParams
) -> pd.DataFrame:
    """Berechnet alle Indikatoren auf dem Handelskalender des S&P 500.

    Eingaben sind Tageskurse mit den Spalten open/high/low/close.
    VIX-Werte und Regime werden zuerst auf ihren eigenen Tagen berechnet und dann
    auf die S&P-Handelstage gelegt; Tage ohne Regime-Daten bekommen "unknown".
    """
    indicators = pd.DataFrame(index=sp500.index)
    indicators["open"] = sp500["open"]  # Ausführungskurs bei Kurslücken (Backtest)
    indicators["close"] = sp500["close"]
    indicators["high"] = sp500["high"]
    indicators["low"] = sp500["low"]

    indicators["rolling_high"] = rolling_high(sp500["high"], params.high_window_days)
    indicators["drawdown_close"] = drawdown(sp500["close"], indicators["rolling_high"])
    indicators["drawdown_low"] = drawdown(sp500["low"], indicators["rolling_high"])

    indicators["vix_close"] = vix["close"].reindex(sp500.index)
    indicators["vix_sma"] = simple_moving_average(vix["close"], params.vix_sma_days).reindex(
        sp500.index
    )

    regime_values = regime_z_score(vixeq["close"], vix["close"], params.regime_window_days)
    indicators["vixeq_close"] = vixeq["close"].reindex(sp500.index)
    indicators["regime_ratio"] = regime_values["regime_ratio"].reindex(sp500.index)
    indicators["regime_z"] = regime_values["regime_z"].reindex(sp500.index)
    indicators["regime_raw"] = classify_regime(indicators["regime_z"], params)
    indicators["regime"] = confirm_regime(indicators["regime_raw"], params.regime_confirm_days)
    return indicators
