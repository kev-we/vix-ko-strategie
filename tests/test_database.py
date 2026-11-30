"""Tests für database.py – laufen mit einer temporären Datenbank, ohne Internet."""

import pandas as pd
import pytest

from vix_ko import database


@pytest.fixture
def connection(tmp_path):
    """Frische, leere Datenbank für jeden Test (pytest räumt tmp_path danach auf)."""
    connection = database.connect(tmp_path / "test.db")
    yield connection
    connection.close()


def make_daily_prices(dates, closes):
    """Hilfsfunktion: kleine Kurstabelle mit open=high=low=close."""
    index = pd.DatetimeIndex(pd.to_datetime(dates), name="date")
    return pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes}, index=index)


def test_daily_prices_roundtrip(connection):
    prices = make_daily_prices(["2024-01-02", "2024-01-03"], [100.0, 101.0])

    rows_written = database.write_daily_prices(connection, "^GSPC", prices)
    stored = database.read_daily_prices(connection, "^GSPC")

    assert rows_written == 2
    pd.testing.assert_frame_equal(stored, prices, check_freq=False)


def test_writing_same_day_twice_replaces_instead_of_duplicating(connection):
    database.write_daily_prices(connection, "^GSPC", make_daily_prices(["2024-01-02"], [100.0]))
    database.write_daily_prices(connection, "^GSPC", make_daily_prices(["2024-01-02"], [105.0]))

    stored = database.read_daily_prices(connection, "^GSPC")

    assert len(stored) == 1
    assert stored["close"].iloc[0] == 105.0


def test_tickers_are_stored_separately(connection):
    database.write_daily_prices(connection, "^GSPC", make_daily_prices(["2024-01-02"], [100.0]))
    database.write_daily_prices(connection, "^VIX", make_daily_prices(["2024-01-02"], [15.0]))

    assert database.read_daily_prices(connection, "^VIX")["close"].iloc[0] == 15.0


def test_last_daily_date(connection):
    assert database.last_daily_date(connection, "^GSPC") is None

    database.write_daily_prices(
        connection, "^GSPC", make_daily_prices(["2024-01-02", "2024-01-05"], [100.0, 102.0])
    )

    assert database.last_daily_date(connection, "^GSPC") == pd.Timestamp("2024-01-05")


def test_summarize_daily_prices(connection):
    database.write_daily_prices(
        connection, "^GSPC", make_daily_prices(["2024-01-02", "2024-01-05"], [100.0, 102.0])
    )

    summary = database.summarize_daily_prices(connection)

    assert summary.loc[0, "ticker"] == "^GSPC"
    assert summary.loc[0, "first_date"] == pd.Timestamp("2024-01-02")
    assert summary.loc[0, "last_date"] == pd.Timestamp("2024-01-05")
    assert summary.loc[0, "row_count"] == 2


def test_hourly_prices_are_stored_in_utc(connection):
    new_york_times = pd.DatetimeIndex(
        ["2024-01-02 09:30", "2024-01-02 10:30"], tz="America/New_York"
    )
    prices = pd.DataFrame(
        {"open": [1.0, 2.0], "high": [1.0, 2.0], "low": [1.0, 2.0], "close": [1.0, 2.0]},
        index=new_york_times,
    )

    database.write_hourly_prices(connection, "^GSPC", prices)
    stored = database.read_hourly_prices(connection, "^GSPC")

    # 09:30 New York (Winterzeit, UTC-5) = 14:30 UTC
    assert stored.index[0] == pd.Timestamp("2024-01-02 14:30", tz="UTC")
    assert database.last_hourly_timestamp(connection, "^GSPC") == pd.Timestamp(
        "2024-01-02 15:30", tz="UTC"
    )
