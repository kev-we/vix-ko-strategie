"""Tests für data_loader.py – Yahoo wird durch Attrappen ersetzt, kein Internet nötig."""

import io
from datetime import date

import pandas as pd
import pytest
from yfinance.exceptions import YFPricesMissingError

from vix_ko import data_loader, database
from vix_ko.config import DataSettings

# Keine Wartezeit zwischen Versuchen, damit Tests schnell laufen
FAST_SETTINGS = DataSettings(retry_base_wait_seconds=0)


@pytest.fixture
def connection(tmp_path):
    connection = database.connect(tmp_path / "test.db")
    yield connection
    connection.close()


def make_yfinance_frame(timestamps, closes):
    """Baut eine Tabelle, wie yfinance sie liefert (Großbuchstaben, Zeitzone New York)."""
    index = pd.DatetimeIndex(timestamps, tz="America/New_York", name="Date")
    return pd.DataFrame(
        {"Open": closes, "High": closes, "Low": closes, "Close": closes, "Volume": 0}, index=index
    )


class FakeTicker:
    """Ersetzt yf.Ticker: merkt sich Aufrufe und gibt vorbereitete Antworten zurück."""

    calls: list[dict] = []
    responses: list = []  # pro Aufruf: DataFrame oder Exception

    def __init__(self, ticker):
        self.ticker = ticker

    def history(self, **arguments):
        FakeTicker.calls.append(arguments)
        response = FakeTicker.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture
def fake_yahoo(monkeypatch):
    FakeTicker.calls = []
    FakeTicker.responses = []
    monkeypatch.setattr(data_loader.yf, "Ticker", FakeTicker)
    return FakeTicker


# ------------------------------------------------------------- Normalisieren


def test_normalize_daily_prices_drops_timezone_and_lowercases():
    raw = make_yfinance_frame(["2024-01-02", "2024-01-03"], [100.0, 101.0])

    prices = data_loader.normalize_daily_prices(raw)

    assert list(prices.columns) == ["open", "high", "low", "close"]
    assert prices.index.tz is None
    assert prices.index[0] == pd.Timestamp("2024-01-02")


def test_normalize_daily_prices_drops_rows_without_close():
    raw = make_yfinance_frame(["2024-01-02", "2024-01-03"], [100.0, float("nan")])

    assert len(data_loader.normalize_daily_prices(raw)) == 1


# ------------------------------------------------------------------ Download


def test_download_retries_after_network_error(fake_yahoo):
    expected = make_yfinance_frame(["2024-01-02"], [100.0])
    fake_yahoo.responses = [ConnectionError("Timeout"), expected]

    result = data_loader.download_prices("^GSPC", "1d", FAST_SETTINGS, period="max")

    assert len(fake_yahoo.calls) == 2
    assert result is expected


def test_download_gives_up_after_max_attempts(fake_yahoo):
    fake_yahoo.responses = [ConnectionError("Timeout")] * FAST_SETTINGS.max_download_attempts

    with pytest.raises(ConnectionError):
        data_loader.download_prices("^GSPC", "1d", FAST_SETTINGS, period="max")
    assert len(fake_yahoo.calls) == FAST_SETTINGS.max_download_attempts


def test_download_returns_empty_without_retry_when_no_data(fake_yahoo):
    fake_yahoo.responses = [YFPricesMissingError("^GSPC", "keine Daten")]

    result = data_loader.download_prices("^GSPC", "1d", FAST_SETTINGS, start="2024-01-06")

    assert result.empty
    assert len(fake_yahoo.calls) == 1


# -------------------------------------------------------------------- Update


def test_first_update_loads_full_history(connection, fake_yahoo):
    fake_yahoo.responses = [make_yfinance_frame(["2024-01-02", "2024-01-03"], [100.0, 101.0])]

    rows_written = data_loader.update_daily_prices(connection, "^GSPC", FAST_SETTINGS)

    assert rows_written == 2
    assert fake_yahoo.calls[0]["period"] == "max"


def test_later_update_only_loads_recent_days_with_overlap(connection, fake_yahoo):
    fake_yahoo.responses = [
        make_yfinance_frame(["2024-01-10"], [100.0]),
        make_yfinance_frame(["2024-01-10", "2024-01-11"], [100.5, 102.0]),
    ]
    data_loader.update_daily_prices(connection, "^GSPC", FAST_SETTINGS)

    data_loader.update_daily_prices(connection, "^GSPC", FAST_SETTINGS)

    # Letzter Tag 10.01. minus 5 Tage Überlappung = 05.01.
    assert fake_yahoo.calls[1]["start"] == "2024-01-05"
    stored = database.read_daily_prices(connection, "^GSPC")
    assert len(stored) == 2  # 10.01. wurde überschrieben, nicht verdoppelt
    assert stored.loc["2024-01-10", "close"] == 100.5


def test_update_all_continues_after_error(connection, fake_yahoo):
    settings = DataSettings(
        daily_tickers=("^GSPC", "^VIX"), hourly_tickers=(), max_download_attempts=1
    )
    fake_yahoo.responses = [ConnectionError("down"), make_yfinance_frame(["2024-01-02"], [15.0])]

    results = data_loader.update_all_prices(connection, settings)

    assert results[0].error_message is not None
    assert results[1].error_message is None
    assert results[1].rows_written == 1


# --------------------------------------------------------- Verfügbarkeitscheck


def test_check_availability_flags_short_history(connection):
    settings = DataSettings(daily_tickers=("^GSPC", "^VIXEQ"), required_history_start=date(2014, 1, 1))
    database.write_daily_prices(
        connection, "^GSPC", data_loader.parse_cboe_csv(io.StringIO("DATE,CLOSE\n01/02/2013,1\n"))
    )
    database.write_daily_prices(
        connection, "^VIXEQ", data_loader.parse_cboe_csv(io.StringIO("DATE,CLOSE\n11/24/2026,50\n"))
    )

    availability = data_loader.check_availability(connection, settings).set_index("ticker")

    assert availability.loc["^GSPC", "covers_required_start"]
    assert not availability.loc["^VIXEQ", "covers_required_start"]


def test_check_availability_lists_missing_ticker(connection):
    settings = DataSettings(daily_tickers=("^GSPC",))

    availability = data_loader.check_availability(connection, settings)

    assert availability.loc[0, "row_count"] == 0
    assert not availability.loc[0, "covers_required_start"]


# ------------------------------------------------------------- CSV-Fallback


def test_parse_cboe_csv_with_full_ohlc():
    csv_text = "DATE,OPEN,HIGH,LOW,CLOSE\n01/02/2014,20,22,19,21\n01/03/2014,21,23,20,22\n"

    prices = data_loader.parse_cboe_csv(io.StringIO(csv_text))

    assert prices.index[0] == pd.Timestamp("2014-01-02")  # US-Format: Monat zuerst
    assert prices.loc["2014-01-02", "high"] == 22.0


def test_parse_cboe_csv_with_close_only_fills_ohlc():
    prices = data_loader.parse_cboe_csv(io.StringIO("Date,Close\n2014-01-02,21.5\n"))

    assert prices.iloc[0].tolist() == [21.5, 21.5, 21.5, 21.5]


def test_parse_cboe_csv_rejects_missing_columns():
    with pytest.raises(ValueError):
        data_loader.parse_cboe_csv(io.StringIO("Datum,Wert\n2014-01-02,21.5\n"))
