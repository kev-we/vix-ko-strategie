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
        daily_tickers=("^GSPC", "^VIX"),
        hourly_tickers=(),
        cboe_history_urls=(),  # kein echter Cboe-Download im Test
        max_download_attempts=1,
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


def test_parse_cboe_csv_with_close_only_leaves_ohlc_empty():
    prices = data_loader.parse_cboe_csv(io.StringIO("Date,Close\n2014-01-02,21.5\n"))

    assert prices.loc["2014-01-02", "close"] == 21.5
    assert prices[["open", "high", "low"]].isna().all().all()


def test_parse_cboe_csv_rejects_missing_columns():
    with pytest.raises(ValueError):
        data_loader.parse_cboe_csv(io.StringIO("Datum,Wert\n2014-01-02,21.5\n"))


# ---------------------------------------------- Echtes Cboe-Format (VIXEQ)
# Kopfzeile und erste/letzte Zeilen 1:1 aus VIXEQ_History.csv von cdn-api.cboe.com
REAL_CBOE_VIXEQ_CSV = (
    "DATE,VIXEQ\n"
    "06/19/2014,20.780000\n"
    "06/20/2014,20.440000\n"
    "06/23/2014,20.840000\n"
    "11/24/2026,50.040000\n"
)


def test_parse_real_cboe_vixeq_format():
    prices = data_loader.parse_cboe_csv(io.StringIO(REAL_CBOE_VIXEQ_CSV))

    assert list(prices.columns) == ["open", "high", "low", "close"]
    assert prices.index[0] == pd.Timestamp("2014-06-19")  # MM/DD/YYYY richtig gelesen
    assert prices.index[-1] == pd.Timestamp("2026-11-24")
    assert prices.loc["2014-06-20", "close"] == 20.44
    assert prices[["open", "high", "low"]].isna().all().all()


def test_parse_cboe_csv_rejects_several_value_columns_without_close():
    with pytest.raises(ValueError):
        data_loader.parse_cboe_csv(io.StringIO("DATE,VIX,VIXEQ\n06/19/2014,12,20\n"))


def test_cboe_close_does_not_erase_yahoo_ohlc(connection):
    yahoo = data_loader.normalize_daily_prices(make_yfinance_frame(["2026-11-24"], [50.21]))
    yahoo["high"] = 51.32
    database.write_daily_prices(connection, "^VIXEQ", yahoo)

    cboe = data_loader.parse_cboe_csv(io.StringIO(REAL_CBOE_VIXEQ_CSV))
    database.write_daily_prices(connection, "^VIXEQ", cboe)

    stored = database.read_daily_prices(connection, "^VIXEQ")
    assert stored.loc["2026-11-24", "close"] == 50.04  # Schlusskurs von Cboe
    assert stored.loc["2026-11-24", "high"] == 51.32  # High von Yahoo bleibt erhalten
    assert pd.isna(stored.loc["2014-06-19", "high"])  # nur Cboe -> High leer


class FakeResponse:
    """Ersetzt die Antwort von urllib.request.urlopen."""

    def __init__(self, body: bytes):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exception_info):
        return False


def test_update_cboe_history_downloads_and_stores(connection, monkeypatch):
    attempts = []

    def fake_urlopen(url, timeout):
        attempts.append((url, timeout))
        if len(attempts) == 1:
            raise TimeoutError("Cboe antwortet nicht")
        return FakeResponse(REAL_CBOE_VIXEQ_CSV.encode())

    monkeypatch.setattr(data_loader.urllib.request, "urlopen", fake_urlopen)

    rows_written = data_loader.update_cboe_history(connection, "^VIXEQ", FAST_SETTINGS)

    assert rows_written == 4
    assert len(attempts) == 2  # erster Versuch scheitert, zweiter klappt
    assert attempts[0][0] == dict(FAST_SETTINGS.cboe_history_urls)["^VIXEQ"]
    assert attempts[0][1] == FAST_SETTINGS.download_timeout_seconds
    assert database.last_daily_date(connection, "^VIXEQ") == pd.Timestamp("2026-11-24")
