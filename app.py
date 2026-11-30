"""Streamlit-Einstieg der VIX-KO-Strategie-App.

Phase 1: Daten laden, Verfügbarkeit prüfen, Rohcharts anzeigen.
Starten mit:  streamlit run app.py
"""

from contextlib import closing

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from vix_ko import data_loader, database
from vix_ko.config import TICKER_DESCRIPTIONS, DataSettings

settings = DataSettings()

# Wie viele Kalendertage der Stundenchart zeigt
HOURLY_CHART_DAYS = 10
# Ab dieser Anzahl Tage wird statt Kerzen eine Linie gezeichnet (Kerzen werden sonst unlesbar).
# Auch ohne Open/High/Low (z. B. Cboe-Daten mit nur Schlusskursen) wird eine Linie gezeichnet.
MAX_DAYS_FOR_CANDLESTICK = 400

st.set_page_config(page_title="VIX-KO-Strategie", layout="wide")


# ------------------------------------------------------------ Daten (gecacht)
# Für jeden Zugriff wird die Datenbank kurz geöffnet und wieder geschlossen.
# "closing" sorgt dafür, dass sie auch bei einem Fehler geschlossen wird.


@st.cache_data
def load_daily_prices(ticker: str) -> pd.DataFrame:
    with closing(database.connect(settings.database_path)) as connection:
        return database.read_daily_prices(connection, ticker)


@st.cache_data
def load_hourly_prices(ticker: str) -> pd.DataFrame:
    with closing(database.connect(settings.database_path)) as connection:
        return database.read_hourly_prices(connection, ticker)


@st.cache_data
def load_availability() -> pd.DataFrame:
    with closing(database.connect(settings.database_path)) as connection:
        return data_loader.check_availability(connection, settings)


def run_update() -> list[data_loader.UpdateResult]:
    """Lädt neue Daten von Yahoo und leert danach den Zwischenspeicher."""
    with closing(database.connect(settings.database_path)) as connection:
        results = data_loader.update_all_prices(connection, settings)
    st.cache_data.clear()
    return results


def show_update_results(results: list[data_loader.UpdateResult]) -> None:
    failed = [result for result in results if result.error_message]
    if failed:
        for result in failed:
            st.error(f"{result.ticker} ({result.interval}): {result.error_message}")
    else:
        st.success("Daten aktualisiert.")
    with st.expander("Details zum Update"):
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Ticker": result.ticker,
                        "Intervall": result.interval,
                        "Zeilen geschrieben": result.rows_written,
                        "Fehler": result.error_message or "",
                    }
                    for result in results
                ]
            ),
            hide_index=True,
        )


# -------------------------------------------------------------------- Charts


def daily_price_chart(prices: pd.DataFrame, title: str) -> go.Figure:
    has_full_ohlc = prices[["open", "high", "low"]].notna().all().all()
    if has_full_ohlc and len(prices) <= MAX_DAYS_FOR_CANDLESTICK:
        trace = go.Candlestick(
            x=prices.index, open=prices["open"], high=prices["high"],
            low=prices["low"], close=prices["close"], name="OHLC",
        )
    else:
        trace = go.Scatter(x=prices.index, y=prices["close"], mode="lines", name="Schlusskurs")
    figure = go.Figure(trace)
    figure.update_layout(
        title=title, height=450, xaxis_rangeslider_visible=True, margin=dict(t=50, b=20)
    )
    return figure


def hourly_price_chart(prices: pd.DataFrame, title: str) -> go.Figure:
    figure = go.Figure(
        go.Candlestick(
            x=prices.index, open=prices["open"], high=prices["high"],
            low=prices["low"], close=prices["close"], name="OHLC",
        )
    )
    figure.update_layout(
        title=title, height=400, xaxis_rangeslider_visible=False, margin=dict(t=50, b=20),
        # Wochenenden und Nachtstunden ausblenden, sonst entstehen große Lücken
        xaxis_rangebreaks=[dict(bounds=["sat", "mon"]), dict(bounds=[16, 9.5], pattern="hour")],
    )
    return figure


# ------------------------------------------------------------------- Sidebar

st.sidebar.header("Daten")
update_clicked = st.sidebar.button("Daten aktualisieren", use_container_width=True)

st.sidebar.subheader("CSV-Import (Fallback)")
st.sidebar.caption(
    "Die VIXEQ-Historie wird bei „Daten aktualisieren“ automatisch von Cboe geladen. "
    "Falls das nicht klappt: CSV von der Cboe-Website hier hochladen "
    "(Spalten DATE,VIXEQ oder DATE,OPEN,HIGH,LOW,CLOSE)."
)
csv_ticker = st.sidebar.selectbox("Ticker für CSV", settings.csv_import_tickers)
csv_file = st.sidebar.file_uploader("CSV-Datei", type="csv")
if csv_file is not None and st.sidebar.button("CSV importieren", use_container_width=True):
    try:
        with closing(database.connect(settings.database_path)) as connection:
            imported_rows = data_loader.import_cboe_csv(connection, csv_ticker, csv_file)
        st.cache_data.clear()
        st.sidebar.success(f"{imported_rows} Zeilen für {csv_ticker} importiert.")
    except ValueError as error:
        st.sidebar.error(f"CSV konnte nicht gelesen werden: {error}")


# ---------------------------------------------------------------- Hauptseite

st.title("VIX-KO-Strategie")
st.caption("Phase 1: Datenbasis – Download, Verfügbarkeit, Rohdaten")

availability = load_availability()
database_is_empty = availability["row_count"].sum() == 0

if update_clicked or database_is_empty:
    spinner_text = (
        "Erster Start: lade komplette Historie von Yahoo Finance …"
        if database_is_empty
        else "Lade neue Daten von Yahoo Finance …"
    )
    with st.spinner(spinner_text):
        update_results = run_update()
    show_update_results(update_results)
    availability = load_availability()

# --- Verfügbarkeit
st.header("Datenverfügbarkeit")
availability_table = pd.DataFrame(
    {
        "Ticker": availability["ticker"],
        "Inhalt": availability["ticker"].map(TICKER_DESCRIPTIONS),
        "Erster Tag": availability["first_date"].dt.date,
        "Letzter Tag": availability["last_date"].dt.date,
        "Handelstage": availability["row_count"],
        f"Ab {settings.required_history_start:%d.%m.%Y} vorhanden": availability[
            "covers_required_start"
        ].map({True: "ja", False: "nein"}),
    }
)
st.dataframe(availability_table, hide_index=True, use_container_width=True)

for row in availability.itertuples():
    if not row.covers_required_start:
        st.warning(
            f"**{row.ticker}** reicht nicht bis {settings.required_history_start:%d.%m.%Y} zurück "
            f"({row.row_count} Handelstage in der Datenbank). Funktionen, die {row.ticker} "
            "brauchen, sind für frühere Zeiträume nicht verfügbar. Abhilfe: CSV-Import in der Sidebar."
        )

# --- Rohcharts Tagesdaten
st.header("Rohdaten (Tageskurse)")
ticker_tabs = st.tabs(list(settings.daily_tickers))
for tab, ticker in zip(ticker_tabs, settings.daily_tickers):
    with tab:
        prices = load_daily_prices(ticker)
        if prices.empty:
            st.info(f"Keine Daten für {ticker}.")
            continue
        st.plotly_chart(
            daily_price_chart(prices, f"{ticker} – {TICKER_DESCRIPTIONS[ticker]}"),
            use_container_width=True,
        )

# --- Stundenchart
st.header(f"Stundenkurse (letzte {HOURLY_CHART_DAYS} Tage)")
hourly_columns = st.columns(len(settings.hourly_tickers))
for column, ticker in zip(hourly_columns, settings.hourly_tickers):
    with column:
        hourly_prices = load_hourly_prices(ticker)
        if hourly_prices.empty:
            st.info(f"Keine Stundendaten für {ticker}.")
            continue
        # Für die Anzeige in New-Yorker Börsenzeit umrechnen
        hourly_prices.index = hourly_prices.index.tz_convert("America/New_York")
        chart_start = hourly_prices.index.max() - pd.Timedelta(days=HOURLY_CHART_DAYS)
        st.plotly_chart(
            hourly_price_chart(hourly_prices[hourly_prices.index >= chart_start], ticker),
            use_container_width=True,
        )
st.caption("Uhrzeiten in New-Yorker Börsenzeit (ET). Stundendaten nur für die Live-Ansicht, nicht für den Backtest.")
