"""Plotly-Charts für die App. Jede Funktion bekommt fertige Daten und gibt eine Figur zurück."""

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from vix_ko.config import StrategyParams
from vix_ko.indicators import REGIME_LABELS, REGIME_UNKNOWN

# Farben je Regime (systemisch/rot = Krise, dispersion/blau = Einzelwerte laufen auseinander)
REGIME_COLORS = {
    "systemic": "#D62728",
    "elevated": "#F28E2B",
    "normal": "#B8C4CC",
    "dispersion": "#4C78A8",
    REGIME_UNKNOWN: "#EEEEEE",
}

# Farben im VIX-Chart: SMA bewusst in kräftigem Orange, damit sie sich vom VIX abhebt
VIX_LINE_COLOR = "#1F77B4"
VIX_SMA_COLOR = "#FF7F0E"

# Wenn Open/High/Low fehlen oder der Zeitraum länger ist, Linie statt Kerzen zeichnen
MAX_DAYS_FOR_CANDLESTICK = 400

CHART_HEIGHT = 420
CHART_MARGIN = dict(t=50, b=20, l=10, r=10)


def stage_drawdown_levels(params: StrategyParams) -> list[float]:
    """Stufen-Schwellen als Abstand zum Hoch, zur Orientierung im Drawdown-Chart.

    Variante A: alle vom (eingefrorenen) Hoch -> -10 / -20 / -30 %
    Variante B1: jede Stufe vom Kurs der vorherigen -> kumuliert ca. -10 / -28 / -50 %
    """
    if params.stage_variant == "A":
        return [-drop for drop in params.stage_drops]
    levels = []
    remaining = 1.0
    for drop in params.stage_drops:
        remaining *= 1 - drop
        levels.append(remaining - 1)
    return levels


def daily_price_chart(prices: pd.DataFrame, title: str) -> go.Figure:
    """Rohdaten: Kerzen bei kurzen Zeiträumen mit vollständigen OHLC-Daten, sonst Linie."""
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
        title=title, height=CHART_HEIGHT, xaxis_rangeslider_visible=True, margin=CHART_MARGIN
    )
    return figure


def hourly_price_chart(prices: pd.DataFrame, title: str) -> go.Figure:
    """Stundenkerzen; Wochenenden und Nachtstunden werden ausgeblendet."""
    figure = go.Figure(
        go.Candlestick(
            x=prices.index, open=prices["open"], high=prices["high"],
            low=prices["low"], close=prices["close"], name="OHLC",
        )
    )
    figure.update_layout(
        title=title, height=CHART_HEIGHT, xaxis_rangeslider_visible=False, margin=CHART_MARGIN,
        xaxis_rangebreaks=[dict(bounds=["sat", "mon"]), dict(bounds=[16, 9.5], pattern="hour")],
    )
    return figure


def sp500_with_high_chart(indicators: pd.DataFrame, params: StrategyParams) -> go.Figure:
    """S&P 500 Schlusskurs und rollierendes 52W-Hoch."""
    figure = go.Figure()
    figure.add_scatter(
        x=indicators.index, y=indicators["close"], mode="lines", name="S&P 500 Schluss"
    )
    figure.add_scatter(
        x=indicators.index, y=indicators["rolling_high"], mode="lines",
        name=f"52W-Hoch ({params.high_window_days} Tage, ohne heute)",
        line=dict(dash="dot", shape="hv"),  # "hv" = Treppenlinie, das Hoch springt
    )
    figure.update_layout(
        title="S&P 500 und 52W-Hoch", height=CHART_HEIGHT, margin=CHART_MARGIN,
        hovermode="x unified", legend=dict(orientation="h", y=-0.15),
    )
    return figure


def drawdown_chart(indicators: pd.DataFrame, params: StrategyParams) -> go.Figure:
    """Abstand zum 52W-Hoch (Schluss und Tagestief) mit Stufen-Schwellen zur Orientierung."""
    figure = go.Figure()
    figure.add_scatter(
        x=indicators.index, y=indicators["drawdown_low"], mode="lines", name="Tagestief",
        line=dict(width=1, color="#F28E2B"),
    )
    figure.add_scatter(
        x=indicators.index, y=indicators["drawdown_close"], mode="lines", name="Schlusskurs",
        line=dict(color="#1F77B4"),
    )
    for stage_number, level in enumerate(stage_drawdown_levels(params), start=1):
        figure.add_hline(
            y=level, line=dict(dash="dash", color="grey", width=1),
            annotation_text=f"Stufe {stage_number} ({level:.0%})", annotation_position="bottom left",
        )
    figure.update_layout(
        title=f"Drawdown zum 52W-Hoch (Stufen-Linien: Variante {params.stage_variant}, Orientierung)",
        height=CHART_HEIGHT, margin=CHART_MARGIN, hovermode="x unified",
        yaxis_tickformat=".0%", legend=dict(orientation="h", y=-0.15),
    )
    return figure


def vix_chart(indicators: pd.DataFrame, params: StrategyParams) -> go.Figure:
    """VIX-Schlusskurs, SMA und Spike-Schwelle X."""
    figure = go.Figure()
    figure.add_scatter(
        x=indicators.index, y=indicators["vix_close"], mode="lines", name="VIX",
        line=dict(color=VIX_LINE_COLOR, width=1.2),
    )
    figure.add_scatter(
        x=indicators.index, y=indicators["vix_sma"], mode="lines",
        name=f"SMA {params.vix_sma_days}", line=dict(color=VIX_SMA_COLOR, width=2.2),
    )
    figure.add_hline(
        y=params.vix_spike_level, line=dict(dash="dash", color="#D62728", width=1),
        annotation_text=f"Spike-Level X = {params.vix_spike_level:g}",
        annotation_position="top left",
    )
    figure.update_layout(
        title="VIX mit gleitendem Durchschnitt", height=CHART_HEIGHT, margin=CHART_MARGIN,
        hovermode="x unified", legend=dict(orientation="h", y=-0.15),
    )
    return figure


def regime_chart(indicators: pd.DataFrame, params: StrategyParams) -> go.Figure:
    """Oben: z-Wert von VIXEQ/VIX mit Regime-Grenzen. Unten: bestätigtes Regime als Farbband."""
    figure = make_subplots(
        rows=2, cols=1, shared_xaxes=True, row_heights=[0.78, 0.22], vertical_spacing=0.04
    )
    figure.add_scatter(
        x=indicators.index, y=indicators["regime_z"], mode="lines", name="z-Wert",
        line=dict(color="#555555", width=1), row=1, col=1,
    )
    # Jede Grenzlinie in der Farbe des Regimes, das sie abgrenzt.
    # Beschriftungen abwechselnd links/rechts, damit sie sich nicht überlappen.
    boundaries = [
        ("systemic", f"systemic < {params.regime_systemic_below:g}",
         params.regime_systemic_below, "bottom left"),
        ("elevated", f"elevated < {params.regime_elevated_below:g}",
         params.regime_elevated_below, "top right"),
        ("dispersion", f"dispersion ≥ {params.regime_dispersion_from:g}",
         params.regime_dispersion_from, "top left"),
    ]
    for regime, label, z_value, position in boundaries:
        figure.add_hline(
            y=z_value, line=dict(dash="dash", color=REGIME_COLORS[regime], width=1.5),
            row=1, col=1, annotation_text=label, annotation_position=position,
            annotation_font=dict(size=11, color=REGIME_COLORS[regime]),
            annotation_bgcolor="rgba(255,255,255,0.8)",
        )

    # Farbband: für jedes Regime eine eigene Balken-Spur, damit die Legende die Farben erklärt
    for regime in (*REGIME_LABELS, REGIME_UNKNOWN):
        regime_days = indicators.index[indicators["regime"] == regime]
        figure.add_bar(
            x=regime_days, y=[1] * len(regime_days), name=regime,
            marker=dict(color=REGIME_COLORS[regime], line=dict(width=0)),
            hovertemplate="%{x|%d.%m.%Y}: " + regime + "<extra></extra>", row=2, col=1,
        )
    figure.update_yaxes(visible=False, row=2, col=1)
    figure.update_layout(
        title=(
            f"Regime: z-Wert von VIXEQ/VIX ({params.regime_window_days} Tage), "
            f"Band = bestätigt nach {params.regime_confirm_days} Tagen"
        ),
        height=CHART_HEIGHT + 80, margin=CHART_MARGIN, bargap=0, barmode="overlay",
        legend=dict(orientation="h", y=-0.12),
    )
    return figure


def savings_plan_chart(daily: pd.DataFrame) -> go.Figure:
    """Depotwert des Sparplans gegenüber der Summe der Einzahlungen."""
    figure = go.Figure()
    figure.add_scatter(
        x=daily.index, y=daily["invested"], mode="lines", name="Einzahlungen (kumuliert)",
        line=dict(color="#7F7F7F", shape="hv", width=1.5),  # Treppe: springt bei jeder Rate
    )
    figure.add_scatter(
        x=daily.index, y=daily["value"], mode="lines", name="Depotwert Sparplan",
        line=dict(color="#2CA02C", width=2),
        fill="tonexty", fillcolor="rgba(44,160,44,0.12)",  # Fläche = Gewinn
    )
    figure.update_layout(
        title="Sparplan ^SP500TR: Depotwert und Einzahlungen", height=CHART_HEIGHT,
        margin=CHART_MARGIN, hovermode="x unified", yaxis_tickformat=",.0f",
        yaxis_title="USD", legend=dict(orientation="h", y=-0.15),
    )
    return figure


def certificate_chart(history: pd.DataFrame, stake: float) -> go.Figure:
    """Oben: S&P 500 und Basispreis (mit KO-Marker). Unten: Wert des Zertifikats."""
    figure = make_subplots(
        rows=2, cols=1, shared_xaxes=True, row_heights=[0.55, 0.45], vertical_spacing=0.06,
        subplot_titles=("S&P 500 und Basispreis (= KO-Barriere)", "Wert des Zertifikats (USD)"),
    )
    figure.add_scatter(
        x=history.index, y=history["underlying_close"], mode="lines", name="S&P 500 Schluss",
        line=dict(color="#1F77B4"), row=1, col=1,
    )
    figure.add_scatter(
        x=history.index, y=history["base_price"], mode="lines", name="Basispreis",
        line=dict(color="#D62728", dash="dash"), row=1, col=1,
    )
    knockout_days = history.index[history["knocked_out_today"]]
    if len(knockout_days):
        figure.add_scatter(
            x=knockout_days, y=history.loc[knockout_days, "base_price"], mode="markers",
            name="Knock-out", marker=dict(color="#D62728", size=12, symbol="x"), row=1, col=1,
        )
    figure.add_scatter(
        x=history.index, y=history["value"], mode="lines", name="Zertifikatwert",
        line=dict(color="#2CA02C", width=2), row=2, col=1,
    )
    figure.add_hline(
        y=stake, line=dict(dash="dot", color="grey", width=1), row=2, col=1,
        annotation_text="Einsatz", annotation_position="bottom left",
    )
    figure.update_layout(
        height=CHART_HEIGHT + 160, margin=CHART_MARGIN, hovermode="x unified",
        legend=dict(orientation="h", y=-0.08),
    )
    return figure


# Farben je Stufe (Kauf) und je Ausstiegsgrund (Verkauf)
STAGE_COLORS = {1: "#9467BD", 2: "#E377C2", 3: "#8C564B"}
EXIT_COLORS = {"E1": "#17BECF", "E2": "#BCBD22", "E3": "#7F7F7F", "E4": "#2CA02C", "KO": "#D62728"}


def strategy_trades_chart(indicators: pd.DataFrame, daily: pd.DataFrame, trades: pd.DataFrame) -> go.Figure:
    """S&P 500 mit eingefrorenem Hoch, Käufen (je Stufe) und Verkäufen (je Grund)."""
    figure = go.Figure()
    figure.add_scatter(
        x=indicators.index, y=indicators["close"], mode="lines", name="S&P 500 Schluss",
        line=dict(color="#1F77B4", width=1.2),
    )
    figure.add_scatter(
        x=daily.index, y=daily["frozen_high"], mode="lines", name="Eingefrorenes Hoch (Zyklus)",
        line=dict(color="#7F7F7F", dash="dot"), connectgaps=False,
    )
    if not trades.empty:
        for stage, stage_trades in trades.groupby("stage"):
            figure.add_scatter(
                x=stage_trades["entry_date"], y=stage_trades["entry_price"], mode="markers",
                name=f"Kauf Stufe {stage}",
                marker=dict(symbol="triangle-up", size=12, color=STAGE_COLORS.get(stage, "black")),
                customdata=stage_trades[["leverage", "cash_spent"]],
                hovertemplate="Kauf Stufe " + str(stage)
                + ": %{y:,.0f}<br>Hebel %{customdata[0]}x, Einsatz %{customdata[1]:,.0f} USD<extra></extra>",
            )
        closed = trades[trades["exit_reason"] != "offen"]
        for reason, reason_trades in closed.groupby("exit_reason"):
            is_knockout = reason == "KO"
            figure.add_scatter(
                x=reason_trades["exit_date"], y=reason_trades["exit_price"], mode="markers",
                name="Knock-out" if is_knockout else f"Verkauf {reason}",
                marker=dict(
                    symbol="x" if is_knockout else "triangle-down", size=12,
                    color=EXIT_COLORS.get(reason, "black"),
                ),
                hovertemplate=("Knock-out" if is_knockout else "Verkauf " + reason)
                + ": %{y:,.0f}<extra></extra>",
            )
    figure.update_layout(
        title="S&P 500 mit Käufen und Verkäufen der Strategie", height=CHART_HEIGHT + 60,
        margin=CHART_MARGIN, hovermode="closest", legend=dict(orientation="h", y=-0.15),
    )
    return figure


def equity_comparison_chart(strategy_daily: pd.DataFrame, savings_daily: pd.DataFrame) -> go.Figure:
    """Depotwert: KO-Strategie gegenüber Sparplan und den Einzahlungen."""
    figure = go.Figure()
    figure.add_scatter(
        x=strategy_daily.index, y=strategy_daily["invested"], mode="lines",
        name="Einzahlungen (kumuliert)", line=dict(color="#7F7F7F", shape="hv", width=1.5),
    )
    figure.add_scatter(
        x=savings_daily.index, y=savings_daily["value"], mode="lines", name="Sparplan ^SP500TR",
        line=dict(color="#2CA02C", width=1.8),
    )
    figure.add_scatter(
        x=strategy_daily.index, y=strategy_daily["value"], mode="lines", name="KO-Strategie",
        line=dict(color="#9467BD", width=2.2),
    )
    figure.update_layout(
        title="Depotwert: KO-Strategie vs. Sparplan (brutto)", height=CHART_HEIGHT,
        margin=CHART_MARGIN, hovermode="x unified", yaxis_tickformat=",.0f", yaxis_title="USD",
        legend=dict(orientation="h", y=-0.15),
    )
    return figure
