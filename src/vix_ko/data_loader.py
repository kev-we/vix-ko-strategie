"""Kursdaten von Yahoo Finance laden und in der SQLite-Datenbank aktualisieren (SPEC 4)."""

import sqlite3
import time
from dataclasses import dataclass
from typing import IO

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFTickerMissingError

from vix_ko import database
from vix_ko.config import DataSettings

# yfinance verschluckt Fehler sonst still und liefert nur eine leere Tabelle.
# Wir wollen echte Fehler sehen, um bei Netzwerkproblemen erneut zu versuchen.
yf.config.debug.hide_exceptions = False


@dataclass
class UpdateResult:
    """Ergebnis eines Updates für einen Ticker (für die Anzeige in der App)."""

    ticker: str
    interval: str
    rows_written: int
    error_message: str | None = None


# ------------------------------------------------------------------ Download


def download_prices(ticker: str, interval: str, settings: DataSettings, **date_range) -> pd.DataFrame:
    """Lädt Kurse von Yahoo, mit Timeout und erneuten Versuchen.

    date_range ist entweder period="max" / "729d" oder start="JJJJ-MM-TT".
    Gibt die Rohdaten von yfinance zurück (leer, wenn es keine Daten gibt).
    """
    for attempt in range(1, settings.max_download_attempts + 1):
        try:
            return yf.Ticker(ticker).history(
                interval=interval,
                auto_adjust=False,  # Indizes: keine Anpassung nötig, Rohkurse verwenden
                actions=False,  # keine Dividenden-/Split-Spalten
                timeout=settings.download_timeout_seconds,
                **date_range,
            )
        except YFTickerMissingError:
            # Kein Netzwerkfehler: Yahoo hat für diesen Zeitraum schlicht keine Daten
            # (z. B. Update am Wochenende). Erneut versuchen bringt nichts.
            return pd.DataFrame()
        except Exception:
            if attempt == settings.max_download_attempts:
                raise
            wait_seconds = settings.retry_base_wait_seconds * 2 ** (attempt - 1)
            time.sleep(wait_seconds)
    return pd.DataFrame()  # wird nie erreicht, beruhigt aber die Typprüfung


def normalize_daily_prices(raw_prices: pd.DataFrame) -> pd.DataFrame:
    """Bringt yfinance-Tagesdaten in unser Format: Index = Datum (ohne Uhrzeit/Zeitzone)."""
    if raw_prices.empty:
        return pd.DataFrame(columns=database.PRICE_COLUMNS)
    prices = raw_prices.rename(columns=str.lower)[database.PRICE_COLUMNS]
    prices = prices.dropna(subset=["close"])
    trading_days = prices.index
    if trading_days.tz is not None:
        # Yahoo liefert z. B. "2026-11-30 00:00 New York" -> wir brauchen nur das Datum
        trading_days = trading_days.tz_localize(None)
    prices.index = trading_days.normalize()
    prices.index.name = "date"
    return prices


def normalize_hourly_prices(raw_prices: pd.DataFrame) -> pd.DataFrame:
    """Bringt yfinance-Stundendaten in unser Format: Index = Zeitstempel in UTC."""
    if raw_prices.empty:
        return pd.DataFrame(columns=database.PRICE_COLUMNS, index=pd.DatetimeIndex([], tz="UTC"))
    prices = raw_prices.rename(columns=str.lower)[database.PRICE_COLUMNS]
    prices = prices.dropna(subset=["close"])
    prices.index = prices.index.tz_convert("UTC")
    prices.index.name = "timestamp"
    return prices


# -------------------------------------------------------------------- Update


def update_daily_prices(connection: sqlite3.Connection, ticker: str, settings: DataSettings) -> int:
    """Aktualisiert Tagesdaten: beim ersten Mal komplette Historie, danach nur Neues."""
    last_date = database.last_daily_date(connection, ticker)
    if last_date is None:
        date_range = {"period": "max"}
    else:
        start = last_date - pd.Timedelta(days=settings.update_overlap_days)
        date_range = {"start": start.strftime("%Y-%m-%d")}
    raw_prices = download_prices(ticker, "1d", settings, **date_range)
    return database.write_daily_prices(connection, ticker, normalize_daily_prices(raw_prices))


def update_hourly_prices(connection: sqlite3.Connection, ticker: str, settings: DataSettings) -> int:
    """Aktualisiert Stundendaten (Yahoo liefert nur ca. 730 Tage rückwirkend)."""
    last_timestamp = database.last_hourly_timestamp(connection, ticker)
    oldest_allowed = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=settings.hourly_history_days)
    if last_timestamp is None or last_timestamp < oldest_allowed:
        date_range = {"period": f"{settings.hourly_history_days}d"}
    else:
        start = last_timestamp - pd.Timedelta(days=settings.update_overlap_days)
        date_range = {"start": start.strftime("%Y-%m-%d")}
    raw_prices = download_prices(ticker, "1h", settings, **date_range)
    return database.write_hourly_prices(connection, ticker, normalize_hourly_prices(raw_prices))


def update_all_prices(connection: sqlite3.Connection, settings: DataSettings) -> list[UpdateResult]:
    """Aktualisiert alle Ticker. Ein Fehler bei einem Ticker stoppt die anderen nicht."""
    jobs = [(ticker, "1d", update_daily_prices) for ticker in settings.daily_tickers]
    jobs += [(ticker, "1h", update_hourly_prices) for ticker in settings.hourly_tickers]

    results = []
    for ticker, interval, update_function in jobs:
        try:
            rows_written = update_function(connection, ticker, settings)
            results.append(UpdateResult(ticker, interval, rows_written))
        except Exception as error:  # Fehler merken und mit dem nächsten Ticker weitermachen
            results.append(UpdateResult(ticker, interval, 0, f"{type(error).__name__}: {error}"))
    return results


# --------------------------------------------------------- Verfügbarkeitscheck


def check_availability(connection: sqlite3.Connection, settings: DataSettings) -> pd.DataFrame:
    """Prüft je Ticker, ab wann Tagesdaten in der Datenbank liegen.

    Spalte 'covers_required_start' ist True, wenn die Daten mindestens
    bis settings.required_history_start zurückreichen (SPEC 4.1).
    """
    summary = database.summarize_daily_prices(connection).set_index("ticker")
    availability = summary.reindex(list(settings.daily_tickers))  # fehlende Ticker -> leere Zeile
    availability["row_count"] = availability["row_count"].fillna(0).astype(int)
    required_start = pd.Timestamp(settings.required_history_start)
    availability["covers_required_start"] = availability["first_date"] <= required_start
    return availability.reset_index()


# ------------------------------------------------------------- CSV-Fallback


def parse_cboe_csv(csv_file: str | IO) -> pd.DataFrame:
    """Liest eine Kurshistorie im Cboe-Format (z. B. VIXEQ_History.csv).

    Erwartet die Spalten DATE und CLOSE (Groß-/Kleinschreibung egal).
    OPEN/HIGH/LOW sind optional; fehlen sie, wird der Schlusskurs eingesetzt.
    Datum im US-Format MM/DD/YYYY oder als JJJJ-MM-TT.
    """
    raw_prices = pd.read_csv(csv_file)
    raw_prices.columns = raw_prices.columns.str.strip().str.lower()
    if "date" not in raw_prices.columns or "close" not in raw_prices.columns:
        raise ValueError("CSV braucht mindestens die Spalten DATE und CLOSE.")

    for column in ["open", "high", "low"]:
        if column not in raw_prices.columns:
            raw_prices[column] = raw_prices["close"]

    raw_prices["date"] = pd.to_datetime(raw_prices["date"], format="mixed", dayfirst=False)
    prices = raw_prices.set_index("date")[database.PRICE_COLUMNS].astype(float)
    return prices.dropna(subset=["close"]).sort_index()


def import_cboe_csv(connection: sqlite3.Connection, ticker: str, csv_file: str | IO) -> int:
    """Importiert eine Cboe-CSV in die Tagesdaten. Gibt Anzahl Zeilen zurück."""
    return database.write_daily_prices(connection, ticker, parse_cboe_csv(csv_file))
