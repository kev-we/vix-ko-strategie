"""SQLite-Zugriff: Tabellen anlegen, Kurse schreiben und lesen (SPEC 4.3).

Kurs-DataFrames haben in diesem Projekt immer die Spalten
open, high, low, close und als Index das Datum bzw. den Zeitstempel.
"""

import sqlite3
from pathlib import Path

import pandas as pd

PRICE_COLUMNS = ["open", "high", "low", "close"]

_CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS prices_daily (
    ticker TEXT,
    date DATE,
    open REAL,
    high REAL,
    low REAL,
    close REAL,
    PRIMARY KEY (ticker, date)
);
CREATE TABLE IF NOT EXISTS prices_hourly (
    ticker TEXT,
    timestamp TEXT,
    open REAL,
    high REAL,
    low REAL,
    close REAL,
    PRIMARY KEY (ticker, timestamp)
);
"""


def connect(database_path: Path) -> sqlite3.Connection:
    """Öffnet die Datenbank (legt Ordner und Tabellen an, falls nötig)."""
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path)
    connection.executescript(_CREATE_TABLES_SQL)
    return connection


# ---------------------------------------------------------------- Tagesdaten


def _without_nan(values: list) -> list:
    """Ersetzt fehlende Werte (NaN) durch None, damit SQLite sie als NULL speichert."""
    return [None if pd.isna(value) else value for value in values]


# Upsert: neue Zeile einfügen; existiert (ticker, date) schon, wird aktualisiert.
# COALESCE(neu, alt) nimmt den neuen Wert, außer er ist leer (NULL) – dann bleibt der alte.
# So überschreibt z. B. die Cboe-CSV (nur Schlusskurse) keine Open/High/Low-Werte von Yahoo.
_UPSERT_DAILY_SQL = """
INSERT INTO prices_daily (ticker, date, open, high, low, close)
VALUES (?, ?, ?, ?, ?, ?)
ON CONFLICT (ticker, date) DO UPDATE SET
    open  = COALESCE(excluded.open,  open),
    high  = COALESCE(excluded.high,  high),
    low   = COALESCE(excluded.low,   low),
    close = COALESCE(excluded.close, close)
"""


def write_daily_prices(connection: sqlite3.Connection, ticker: str, prices: pd.DataFrame) -> int:
    """Schreibt Tageskurse. Vorhandene Werte werden überschrieben, aber nie durch leere Werte.

    Gibt die Anzahl geschriebener Zeilen zurück.
    """
    rows = [
        (ticker, trading_day.strftime("%Y-%m-%d"), *_without_nan(values))
        for trading_day, *values in prices[PRICE_COLUMNS].itertuples()
    ]
    with connection:  # "with" sorgt für commit bzw. rollback bei Fehler
        connection.executemany(_UPSERT_DAILY_SQL, rows)
    return len(rows)


def read_daily_prices(connection: sqlite3.Connection, ticker: str) -> pd.DataFrame:
    """Liest alle Tageskurse eines Tickers, aufsteigend nach Datum."""
    prices = pd.read_sql_query(
        "SELECT date, open, high, low, close FROM prices_daily WHERE ticker = ? ORDER BY date",
        connection,
        params=(ticker,),
        parse_dates=["date"],
    )
    return prices.set_index("date")


def last_daily_date(connection: sqlite3.Connection, ticker: str) -> pd.Timestamp | None:
    """Letzter gespeicherter Handelstag eines Tickers, oder None wenn keiner da ist."""
    (last_date,) = connection.execute(
        "SELECT MAX(date) FROM prices_daily WHERE ticker = ?", (ticker,)
    ).fetchone()
    return pd.Timestamp(last_date) if last_date else None


def summarize_daily_prices(connection: sqlite3.Connection) -> pd.DataFrame:
    """Übersicht je Ticker: erster Tag, letzter Tag, Anzahl Zeilen."""
    return pd.read_sql_query(
        "SELECT ticker, MIN(date) AS first_date, MAX(date) AS last_date, COUNT(*) AS row_count "
        "FROM prices_daily GROUP BY ticker ORDER BY ticker",
        connection,
        parse_dates=["first_date", "last_date"],
    )


# --------------------------------------------------------------- Stundendaten
# Zeitstempel werden einheitlich in UTC gespeichert (z. B. "2026-11-30 14:30:00+00:00"),
# damit Sortieren als Text korrekt funktioniert. Für die Anzeige wird umgerechnet.


def write_hourly_prices(connection: sqlite3.Connection, ticker: str, prices: pd.DataFrame) -> int:
    """Schreibt Stundenkurse (Index muss zeitzonenbehaftet sein). Gibt Anzahl Zeilen zurück."""
    timestamps_utc = prices.index.tz_convert("UTC")
    rows = [
        (ticker, str(timestamp), *values)
        for timestamp, values in zip(timestamps_utc, prices[PRICE_COLUMNS].to_numpy().tolist())
    ]
    with connection:
        connection.executemany(
            "INSERT OR REPLACE INTO prices_hourly (ticker, timestamp, open, high, low, close) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
    return len(rows)


def read_hourly_prices(connection: sqlite3.Connection, ticker: str) -> pd.DataFrame:
    """Liest alle Stundenkurse eines Tickers; Index ist ein UTC-Zeitstempel."""
    prices = pd.read_sql_query(
        "SELECT timestamp, open, high, low, close FROM prices_hourly "
        "WHERE ticker = ? ORDER BY timestamp",
        connection,
        params=(ticker,),
    )
    prices["timestamp"] = pd.to_datetime(prices["timestamp"], utc=True)
    return prices.set_index("timestamp")


def last_hourly_timestamp(connection: sqlite3.Connection, ticker: str) -> pd.Timestamp | None:
    """Letzter gespeicherter Stunden-Zeitstempel (UTC), oder None."""
    (last_timestamp,) = connection.execute(
        "SELECT MAX(timestamp) FROM prices_hourly WHERE ticker = ?", (ticker,)
    ).fetchone()
    return pd.Timestamp(last_timestamp) if last_timestamp else None
