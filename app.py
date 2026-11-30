"""Streamlit-Einstieg der VIX-KO-Strategie-App.

Phase 5: Backtest-Kern (Stufen A/B1, Ausstieg E4), Sparplan, Indikatoren, Datenbasis.
Starten mit:  streamlit run app.py
"""

from contextlib import closing
from dataclasses import replace
from datetime import date

import pandas as pd
import streamlit as st

from vix_ko import baselines, charts, costs, data_loader, database, indicators, metrics
from vix_ko.certificate import KnockOutCertificate, value_history
from vix_ko.strategy import StrategyResult, run_backtest
from vix_ko.config import TICKER_DESCRIPTIONS, DataSettings, StrategyParams

settings = DataSettings()
default_params = StrategyParams()

# Wie viele Kalendertage der Stundenchart zeigt
HOURLY_CHART_DAYS = 10

# Wählbare Hebel-Sets (SPEC 3: [3,5,10] Betreuer, [3,4,6] Annahme)
LEVERAGE_SET_OPTIONS = {"3 / 5 / 10": (3, 5, 10), "3 / 4 / 6": (3, 4, 6)}

# Voreinstellungen für den KO-Zertifikat-Rechner (Corona: Stufe 2 bei Variante A)
CALCULATOR_DEFAULT_ENTRY = date(2020, 3, 11)
CALCULATOR_DEFAULT_STAKE = 1000.0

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


@st.cache_data
def load_indicators(params: StrategyParams) -> pd.DataFrame:
    """Indikatoren auf der GANZEN Historie (damit z. B. das 52W-Hoch am Zeitraum-Anfang stimmt)."""
    return indicators.compute_indicators(
        load_daily_prices("^GSPC"), load_daily_prices("^VIX"), load_daily_prices("^VIXEQ"), params
    )


@st.cache_data
def load_savings_plan(params: StrategyParams) -> baselines.SavingsPlanResult:
    return baselines.savings_plan(load_daily_prices("^SP500TR"), params)


@st.cache_data
def load_strategy(params: StrategyParams) -> StrategyResult:
    return run_backtest(load_indicators(params), params)


def run_update() -> list[data_loader.UpdateResult]:
    """Lädt neue Daten (Cboe + Yahoo) und leert danach den Zwischenspeicher."""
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
                        "Quelle/Intervall": result.interval,
                        "Zeilen geschrieben": result.rows_written,
                        "Fehler": result.error_message or "",
                    }
                    for result in results
                ]
            ),
            hide_index=True,
        )


def regime_thresholds_are_valid(params: StrategyParams) -> bool:
    """Die Regime-Grenzen müssen von unten nach oben echt steigen."""
    return params.regime_systemic_below < params.regime_elevated_below < params.regime_dispersion_from


# ------------------------------------------------------------------- Sidebar
# Jeder Regler startet beim Default aus StrategyParams. Am Ende wird daraus ein neuer
# Parametersatz gebaut (replace = Kopie mit geänderten Feldern).

st.sidebar.header("Parameter")

st.sidebar.subheader("Zeitraum")
period_start = st.sidebar.date_input(
    "Start", value=default_params.backtest_start, min_value=date(1990, 1, 2), format="DD.MM.YYYY"
)
period_end = st.sidebar.date_input("Ende", value=date.today(), format="DD.MM.YYYY")

st.sidebar.subheader("Ansparen")
monthly_savings = st.sidebar.slider(
    "Sparrate pro Monat (USD)", 50, 5000, int(default_params.monthly_savings), step=50
)

st.sidebar.subheader("Einstieg")
stage_variant = st.sidebar.radio(
    "Stufen-Variante", ["B1", "A"], index=["B1", "A"].index(default_params.stage_variant),
    horizontal=True,
    help="B1: jede Stufe vom Auslösekurs der vorherigen (Beck). A: alle vom eingefrorenen Hoch.",
)
st.sidebar.caption(f"52W-Hoch-Fenster: {default_params.high_window_days} Handelstage (fest)")
with st.sidebar.expander("Stufen anpassen"):
    st.caption("Fall je Stufe in % und Anteil am vorhandenen Cash (Stufe 3 = 100 % = alles).")
    stage_drops = []
    tranche_shares = []
    for stage_index in range(len(default_params.stage_drops)):
        drop_column, share_column = st.columns(2)
        stage_drops.append(
            drop_column.number_input(
                f"Stufe {stage_index + 1}: Fall %", 1.0, 90.0,
                default_params.stage_drops[stage_index] * 100, step=1.0,
            ) / 100
        )
        tranche_shares.append(
            share_column.number_input(
                f"Stufe {stage_index + 1}: Anteil %", 1.0, 100.0,
                default_params.tranche_shares[stage_index] * 100, step=5.0,
            ) / 100
        )
leverage_set_label = st.sidebar.radio(
    "Hebel je Stufe", list(LEVERAGE_SET_OPTIONS), horizontal=True,
    help="Stufe 1 / 2 / 3. 3/5/10 vom Betreuer, 3/4/6 als vorsichtigere Annahme.",
)

st.sidebar.subheader("KO-Zertifikat")
financing_rate_percent = st.sidebar.slider(
    "Finanzierungssatz p. a. (%)", 0.0, 15.0, default_params.financing_rate * 100, step=0.05,
    help="Der Basispreis steigt täglich um diesen Satz (HSBC-Produktseite: 7,45 %).",
)

st.sidebar.subheader("VIX / Regime")
vix_spike_level = st.sidebar.slider(
    "VIX-Spike-Level X", 15.0, 60.0, default_params.vix_spike_level, step=1.0
)
vix_sma_days = st.sidebar.slider("VIX-SMA (Tage)", 3, 50, default_params.vix_sma_days)
regime_window_days = st.sidebar.slider(
    "Regime-Fenster (Tage)", 20, 250, default_params.regime_window_days
)
regime_confirm_days = st.sidebar.slider(
    "Regime bestätigt nach (Tagen in Folge)", 1, 20, default_params.regime_confirm_days,
    help="Ein neues Regime gilt erst, wenn es so viele Handelstage in Folge besteht. 1 = ungeglättet.",
)
with st.sidebar.expander("Regime-Grenzen (z-Wert)"):
    st.caption(
        "Krise = niedriger z-Wert (VIXEQ/VIX fällt, weil die Korrelation steigt). "
        "−1,5σ entspricht der Grenze des Regime Detectors, die übrigen sind Annahmen."
    )
    regime_systemic_below = st.number_input(
        "systemic unter", value=default_params.regime_systemic_below, step=0.1
    )
    regime_elevated_below = st.number_input(
        "elevated unter", value=default_params.regime_elevated_below, step=0.1
    )
    regime_dispersion_from = st.number_input(
        "dispersion ab", value=default_params.regime_dispersion_from, step=0.1
    )

st.sidebar.subheader("Kosten")
fee_per_order = st.sidebar.number_input(
    "Ordergebühr (USD)", min_value=0.0, value=default_params.fee_per_order, step=0.5,
    help="Gilt für jede Order: Sparplan-Rate und (ab Phase 5) jeder Kauf/Verkauf der Strategie.",
)

params = replace(
    default_params,
    backtest_start=period_start,
    backtest_end=period_end,
    monthly_savings=float(monthly_savings),
    fee_per_order=fee_per_order,
    stage_variant=stage_variant,
    stage_drops=tuple(stage_drops),
    tranche_shares=tuple(tranche_shares),
    leverage_set=LEVERAGE_SET_OPTIONS[leverage_set_label],
    financing_rate=financing_rate_percent / 100,
    vix_spike_level=vix_spike_level,
    vix_sma_days=vix_sma_days,
    regime_window_days=regime_window_days,
    regime_confirm_days=regime_confirm_days,
    regime_systemic_below=regime_systemic_below,
    regime_elevated_below=regime_elevated_below,
    regime_dispersion_from=regime_dispersion_from,
)
if not regime_thresholds_are_valid(params):
    st.sidebar.error("Regime-Grenzen müssen aufsteigend sein – Defaults werden verwendet.")
    params = replace(
        params,
        regime_systemic_below=default_params.regime_systemic_below,
        regime_elevated_below=default_params.regime_elevated_below,
        regime_dispersion_from=default_params.regime_dispersion_from,
    )

st.sidebar.header("Daten")
update_clicked = st.sidebar.button("Daten aktualisieren", use_container_width=True)


# ---------------------------------------------------------------- Hauptseite

st.title("VIX-KO-Strategie")

availability = load_availability()
database_is_empty = availability["row_count"].sum() == 0

if update_clicked or database_is_empty:
    spinner_text = (
        "Erster Start: lade komplette Historie (Yahoo Finance und Cboe) …"
        if database_is_empty
        else "Lade neue Daten …"
    )
    with st.spinner(spinner_text):
        update_results = run_update()
    show_update_results(update_results)
    availability = load_availability()

indicator_tab, backtest_tab, data_tab = st.tabs(["Indikatoren", "Backtest", "Daten"])


# ------------------------------------------------------------ Tab Indikatoren

with indicator_tab:
    all_indicators = load_indicators(params)
    shown = all_indicators.loc[pd.Timestamp(params.backtest_start) : pd.Timestamp(params.backtest_end)]

    if shown.empty:
        st.info("Im gewählten Zeitraum liegen keine Daten vor.")
    else:
        latest_day = shown.index[-1]
        latest = shown.iloc[-1]
        st.subheader(f"Stand {latest_day:%d.%m.%Y}")
        metric_columns = st.columns(6)
        metric_columns[0].metric("S&P 500", f"{latest['close']:,.2f}")
        metric_columns[1].metric("52W-Hoch", f"{latest['rolling_high']:,.2f}")
        metric_columns[2].metric("Drawdown (Schluss)", f"{latest['drawdown_close']:.1%}")
        metric_columns[3].metric("VIX", f"{latest['vix_close']:.2f}")
        metric_columns[4].metric(f"VIX-SMA {params.vix_sma_days}", f"{latest['vix_sma']:.2f}")
        metric_columns[5].metric("Regime", latest["regime"])

        unknown_regime_days = int((shown["regime"] == indicators.REGIME_UNKNOWN).sum())
        if unknown_regime_days:
            st.info(
                f"An {unknown_regime_days} Handelstagen im Zeitraum ist das Regime „unknown“: "
                "VIXEQ-Daten gibt es erst ab 19.06.2014, danach braucht das Regime-Fenster "
                f"{params.regime_window_days} Tage Vorlauf plus {params.regime_confirm_days} Tage "
                "Bestätigung. Der Regime-Filter wird dort übersprungen."
            )

        st.plotly_chart(charts.sp500_with_high_chart(shown, params), use_container_width=True)
        st.plotly_chart(charts.drawdown_chart(shown, params), use_container_width=True)
        st.caption(
            "Das 52W-Hoch an Tag t nutzt nur die Tageshochs bis t-1 (kein Blick in die Zukunft). "
            "Die Stufen lösen später über das Tagestief aus, daher sind beide Linien eingezeichnet. "
            "Die Stufen-Linien dienen nur der Orientierung: Im Backtest werden Stufe 2 und 3 vom "
            "eingefrorenen Hoch (A) bzw. vom Auslösekurs der Vorstufe (B1) gemessen."
        )
        st.plotly_chart(charts.vix_chart(shown, params), use_container_width=True)
        st.plotly_chart(charts.regime_chart(shown, params), use_container_width=True)


# --------------------------------------------------------------- Tab Backtest

# Phase 5 kann noch keine VIX-/Regime-Filter und nur Ausstieg E4
PHASE_5_OVERRIDES = dict(vix_filter="none", regime_filter_entry=False, exit_rules=("E4",))

with backtest_tab:
    st.subheader("KO-Strategie")
    st.info(
        "Phase 5 (Backtest-Kern): Stufen-Einstieg ohne VIX- und Regime-Filter, "
        "Ausstieg nur E4 (eingefrorenes 52W-Hoch). VIX-Filter folgt in Phase 6, E1–E3 in Phase 7."
    )
    strategy_params = replace(params, **PHASE_5_OVERRIDES)
    try:
        strategy = load_strategy(strategy_params)
        savings_for_comparison = load_savings_plan(strategy_params)
    except ValueError as error:
        st.info(str(error))
    else:
        strategy_result = metrics.strategy_metrics(strategy)
        strategy_portfolio = strategy_result.portfolio
        savings_portfolio = metrics.savings_plan_metrics(savings_for_comparison)

        card_columns = st.columns(5)
        card_columns[0].metric(
            "Endwert brutto (USD)", f"{strategy_portfolio.final_value:,.0f}",
            delta=f"{strategy_portfolio.final_value - savings_portfolio.final_value:,.0f} vs. Sparplan",
        )
        card_columns[1].metric(
            "XIRR p. a.", f"{strategy_portfolio.xirr:.2%}",
            delta=f"{(strategy_portfolio.xirr - savings_portfolio.xirr) * 100:+.2f} Pp. vs. Sparplan",
        )
        card_columns[2].metric(
            "Max. Drawdown Depot", f"{strategy_portfolio.max_drawdown:.1%}",
            help="Größter Rückgang des Depotwerts (Cash + Zertifikate). Am Anfang ist das Depot "
            "klein, ein Crash in dieser Zeit wirkt prozentual stark.",
        )
        card_columns[3].metric(
            "Zyklen / Tranchen / KOs",
            f"{strategy_result.number_of_cycles} / {strategy_result.number_of_tranches} / "
            f"{strategy_result.number_of_knockouts}",
        )
        card_columns[4].metric(
            "Nur Cash", f"{strategy_result.cash_only_share:.0%}",
            help="Anteil der Handelstage ohne offene Tranche (Kapital liegt nur als Cash vor).",
        )

        st.plotly_chart(
            charts.equity_comparison_chart(strategy.daily, savings_for_comparison.daily),
            use_container_width=True,
        )
        shown_indicators = load_indicators(strategy_params).loc[
            strategy.daily.index[0] : strategy.daily.index[-1]
        ]
        st.plotly_chart(
            charts.strategy_trades_chart(shown_indicators, strategy.daily, strategy.trades),
            use_container_width=True,
        )

        st.markdown("**Trades**")
        if strategy.trades.empty:
            st.caption("Keine Trades im Zeitraum.")
        else:
            st.dataframe(
                strategy.trades.rename(
                    columns={
                        "tranche": "Tranche", "cycle": "Zyklus", "stage": "Stufe",
                        "leverage": "Hebel", "entry_date": "Kauf am", "entry_price": "Kaufkurs",
                        "base_price_at_entry": "Basispreis", "cash_spent": "Einsatz",
                        "exit_date": "Verkauf am", "exit_price": "Verkaufskurs",
                        "proceeds": "Erlös", "open_value": "Wert (offen)", "profit": "Gewinn",
                        "exit_reason": "Grund", "holding_days": "Haltedauer (Tage)",
                    }
                ).style.format(
                    {
                        "Kaufkurs": "{:,.2f}", "Basispreis": "{:,.2f}", "Einsatz": "{:,.0f}",
                        "Verkaufskurs": "{:,.2f}", "Erlös": "{:,.0f}", "Wert (offen)": "{:,.0f}",
                        "Gewinn": "{:,.0f}", "Kauf am": "{:%d.%m.%Y}", "Verkauf am": "{:%d.%m.%Y}",
                    },
                    na_rep="–",
                ),
                hide_index=True, use_container_width=True,
            )
        with st.expander("Zyklus-Ereignisse"):
            st.dataframe(strategy.events, hide_index=True, use_container_width=True)
        st.caption(
            "Brutto, Steuern folgen in Phase 8. Offene Tranchen sind am letzten Tag zum "
            "Schlusskurs bewertet (ohne Verkaufskosten). Cash ist unverzinst. Ein neuer Kauf "
            "wird am Kauftag vorsichtig mit dem Tagestief auf Knock-out geprüft."
        )

    st.divider()
    st.subheader("Sparplan (Baseline)")
    st.caption(
        f"Am ersten Handelstag jedes Monats {params.monthly_savings:,.0f} USD in den S&P 500 "
        f"Total Return (^SP500TR, inkl. Dividenden), abzüglich {params.fee_per_order:g} USD "
        f"Ordergebühr und {params.spread_pct:.2%} Spread. Kauf zum Eröffnungskurs, nie verkaufen."
    )
    try:
        savings = load_savings_plan(params)
    except ValueError as error:
        st.info(str(error))
    else:
        savings_metrics = metrics.savings_plan_metrics(savings)
        first_day, last_day = savings.daily.index[0], savings.daily.index[-1]
        st.markdown(f"**Zeitraum:** {first_day:%d.%m.%Y} bis {last_day:%d.%m.%Y}")

        card_columns = st.columns(5)
        card_columns[0].metric("Endwert brutto (USD)", f"{savings_metrics.final_value:,.0f}")
        card_columns[1].metric(
            "Einzahlungen (USD)", f"{savings_metrics.total_invested:,.0f}",
            help=f"{savings_metrics.number_of_purchases} Raten, davon "
            f"{savings_metrics.total_costs:,.0f} USD Kosten (Gebühren + Spread)",
        )
        card_columns[2].metric(
            "Gewinn brutto (USD)", f"{savings_metrics.profit:,.0f}",
            delta=f"{savings_metrics.profit / savings_metrics.total_invested:.0%} auf Einzahlungen",
        )
        card_columns[3].metric(
            "XIRR p. a.", f"{savings_metrics.xirr:.2%}",
            help="Geldgewichtete Rendite pro Jahr: berücksichtigt, wann jede Rate eingezahlt wurde.",
        )
        card_columns[4].metric(
            "Max. Drawdown Depot", f"{savings_metrics.max_drawdown:.1%}",
            help="Größter Rückgang des Depotwerts vom Höchststand. Laufende Einzahlungen "
            "füllen das Depot wieder auf, daher kann er kleiner sein als der des Index.",
        )

        st.plotly_chart(charts.savings_plan_chart(savings.daily), use_container_width=True)

        notes = [
            "Brutto-Werte: Steuern werden in Phase 8 ergänzt.",
            f"Kosten je Rate wie bei der Strategie: {params.fee_per_order:g} USD Ordergebühr "
            f"+ {params.spread_pct:.2%} Spread vom Ordervolumen.",
            "Vereinfachung: Alle Beträge in USD, Wechselkurs ignoriert.",
            "Vereinfachung: ^SP500TR ist ein Index, keine ETF-Kosten (TER) berücksichtigt.",
        ]
        if savings.close_fallback_days:
            fallback_dates = savings.purchases.index[savings.purchases["price_source"] == "close"]
            notes.append(
                f"Vereinfachung: An {savings.close_fallback_days} Kauftag(en) "
                f"({', '.join(f'{day:%d.%m.%Y}' for day in fallback_dates)}) fehlt ein echter "
                "Eröffnungskurs (Open = Close bei Yahoo), dort wurde zum Schlusskurs gekauft."
            )
        st.caption("  \n".join(notes))

        with st.expander("Alle Käufe"):
            st.dataframe(
                savings.purchases.rename(
                    columns={
                        "price": "Kurs", "price_source": "Kursart", "payment": "Rate (USD)",
                        "fee": "Gebühr (USD)", "spread_cost": "Spread (USD)",
                        "units_bought": "Anteile",
                    }
                ),
                use_container_width=True,
            )


    # ------------------------------------------------- KO-Zertifikat-Rechner
    with st.expander("KO-Zertifikat-Rechner (Modell aus SPEC 6 ausprobieren)"):
        st.caption(
            "Kauf eines Turbo-Long-Zertifikats auf den S&P 500 zum Eröffnungskurs des gewählten "
            "Tages. Basispreis = Kaufkurs · (1 − 1/Hebel), steigt täglich mit dem "
            "Finanzierungssatz. Knock-out, sobald das Tagestief den Basispreis erreicht."
        )
        input_columns = st.columns(3)
        calculator_entry = input_columns[0].date_input(
            "Kaufdatum", value=CALCULATOR_DEFAULT_ENTRY, min_value=date(1990, 1, 2),
            format="DD.MM.YYYY",
        )
        calculator_leverage = input_columns[1].selectbox("Hebel", params.leverage_set)
        calculator_stake = input_columns[2].number_input(
            "Einsatz (USD)", min_value=10.0, value=CALCULATOR_DEFAULT_STAKE, step=100.0
        )

        sp500_prices = load_daily_prices("^GSPC").loc[
            pd.Timestamp(calculator_entry) : pd.Timestamp(params.backtest_end)
        ]
        if sp500_prices.empty:
            st.info("Keine S&P-500-Kurse ab diesem Datum.")
        else:
            entry_day = sp500_prices.index[0]
            purchase = costs.buy_with_cash(calculator_stake, params)
            certificate = KnockOutCertificate.buy(
                entry_day, sp500_prices.at[entry_day, "open"], calculator_leverage,
                purchase.order_volume, params.financing_rate,
            )
            history = value_history(certificate, sp500_prices)
            last_day = history.index[-1]

            result_columns = st.columns(5)
            result_columns[0].metric(
                "Kaufkurs (Open)", f"{certificate.entry_price:,.2f}",
                help=f"Erster Handelstag ab Kaufdatum: {entry_day:%d.%m.%Y}",
            )
            result_columns[1].metric(
                "Basispreis beim Kauf", f"{certificate.initial_base_price:,.2f}",
                help=f"Knock-out bei {-1 / calculator_leverage:.1%} vom Kaufkurs",
            )
            result_columns[2].metric(
                "Knock-out",
                f"{certificate.knockout_date:%d.%m.%Y}" if certificate.is_knocked_out else "nein",
            )
            result_columns[3].metric(
                f"Wert am {last_day:%d.%m.%Y}", f"{history['value'].iloc[-1]:,.0f}",
                delta=f"{history['value'].iloc[-1] / calculator_stake - 1:.0%} auf Einsatz",
            )
            final_leverage = history["effective_leverage"].iloc[-1]
            result_columns[4].metric(
                "Effektiver Hebel heute", "–" if certificate.is_knocked_out else f"{final_leverage:.2f}"
            )
            st.plotly_chart(
                charts.certificate_chart(history, calculator_stake), use_container_width=True
            )
            closest_distance = (sp500_prices["low"] / history["base_price"] - 1).min()
            st.caption(
                f"Einsatz {calculator_stake:,.0f} USD, davon {purchase.total_costs:.2f} USD Kosten "
                f"(Gebühr + Spread). Engster Abstand Tagestief zu Basispreis: "
                f"{closest_distance:+.1%}. Am Kauftag wird das Tagestief mitgeprüft "
                "(vorsichtig: der Kurs könnte nach dem Kauf noch so tief gefallen sein)."
            )


# ------------------------------------------------------------------ Tab Daten

with data_tab:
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
                f"**{row.ticker}** reicht nicht bis {settings.required_history_start:%d.%m.%Y} "
                f"zurück ({row.row_count} Handelstage in der Datenbank). Funktionen, die "
                f"{row.ticker} brauchen, sind für frühere Zeiträume nicht verfügbar."
            )

    with st.expander("CSV-Import (Fallback)"):
        st.caption(
            "Die VIXEQ-Historie wird bei „Daten aktualisieren“ automatisch von Cboe geladen. "
            "Falls das nicht klappt: CSV von der Cboe-Website hier hochladen "
            "(Spalten DATE,VIXEQ oder DATE,OPEN,HIGH,LOW,CLOSE)."
        )
        csv_ticker = st.selectbox("Ticker für CSV", settings.csv_import_tickers)
        csv_file = st.file_uploader("CSV-Datei", type="csv")
        if csv_file is not None and st.button("CSV importieren"):
            try:
                with closing(database.connect(settings.database_path)) as connection:
                    imported_rows = data_loader.import_cboe_csv(connection, csv_ticker, csv_file)
                st.cache_data.clear()
                st.success(f"{imported_rows} Zeilen für {csv_ticker} importiert.")
            except ValueError as error:
                st.error(f"CSV konnte nicht gelesen werden: {error}")

    st.header("Rohdaten (Tageskurse)")
    ticker_tabs = st.tabs(list(settings.daily_tickers))
    for tab, ticker in zip(ticker_tabs, settings.daily_tickers):
        with tab:
            prices = load_daily_prices(ticker)
            if prices.empty:
                st.info(f"Keine Daten für {ticker}.")
                continue
            st.plotly_chart(
                charts.daily_price_chart(prices, f"{ticker} – {TICKER_DESCRIPTIONS[ticker]}"),
                use_container_width=True,
            )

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
                charts.hourly_price_chart(hourly_prices[hourly_prices.index >= chart_start], ticker),
                use_container_width=True,
            )
    st.caption(
        "Uhrzeiten in New-Yorker Börsenzeit (ET). Stundendaten nur für die Live-Ansicht, "
        "nicht für den Backtest."
    )
