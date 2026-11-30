"""Zentrale Einstellungen. Alle Zahlen stehen hier, nicht verstreut im Code."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path

# Projektordner = zwei Ebenen über dieser Datei (src/vix_ko/config.py -> Projekt)
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Klartext-Beschreibung je Ticker für die Oberfläche (SPEC 4.1)
TICKER_DESCRIPTIONS = {
    "^GSPC": "S&P 500 (Kursindex)",
    "^VIX": "VIX (Volatilitätsindex)",
    "^VIXEQ": "Cboe S&P 500 Constituent Volatility Index",
    "^SP500TR": "S&P 500 Total Return (inkl. Dividenden)",
}


@dataclass(frozen=True)
class DataSettings:
    """Einstellungen für Datenbank und Download (SPEC 4)."""

    # Speicherort der SQLite-Datenbank
    database_path: Path = PROJECT_ROOT / "data" / "market.db"

    # Ticker mit Tagesdaten (für Backtest und Live-Ansicht)
    daily_tickers: tuple[str, ...] = ("^GSPC", "^VIX", "^VIXEQ", "^SP500TR")

    # Ticker mit Stundendaten (nur Live-Ansicht, SPEC 4.2)
    hourly_tickers: tuple[str, ...] = ("^GSPC", "^VIX")

    # Yahoo liefert Stundendaten nur für ca. 730 Tage rückwirkend
    hourly_history_days: int = 729

    # Wie lange auf eine Antwort von Yahoo gewartet wird (Sekunden)
    download_timeout_seconds: int = 20

    # Wie oft ein Download insgesamt versucht wird
    max_download_attempts: int = 4

    # Wartezeit vor dem 2. Versuch; verdoppelt sich danach (2, 4, 8 s)
    retry_base_wait_seconds: float = 2.0

    # Beim Update werden die letzten Tage erneut geladen, weil der
    # letzte gespeicherte Tag evtl. noch nicht final war (z. B. mitten im Handel)
    update_overlap_days: int = 5

    # Ab wann Daten mindestens vorliegen sollten (= Default-Backtest-Start)
    required_history_start: date = date(2014, 1, 1)

    # Für diese Ticker wird ein CSV-Import angeboten, falls Yahoo zu wenig liefert
    csv_import_tickers: tuple[str, ...] = ("^VIXEQ",)

    # Historie direkt von Cboe (Yahoo hat für ^VIXEQ nur wenige Tage).
    # Paare aus (Ticker, URL). Format: "DATE,VIXEQ", Datum MM/DD/YYYY, nur Schlusskurse.
    cboe_history_urls: tuple[tuple[str, str], ...] = (
        (
            "^VIXEQ",
            "https://cdn-api.cboe.com/api/global/us_indices/daily_prices/VIXEQ_History.csv",
        ),
    )


@dataclass(frozen=True)
class StrategyParams:
    """Alle Strategie-Parameter mit Defaults (SPEC 3). Quelle steht jeweils im Kommentar.

    frozen=True: Ein Parametersatz kann nach dem Anlegen nicht mehr verändert werden.
    Varianten erzeugt man mit dataclasses.replace(params, feld=neuer_wert).
    """

    # --- Ansparen (SPEC 5.1)
    monthly_savings: float = 500.0  # USD pro Monat; Annahme

    # --- Einstieg (SPEC 5.2, 5.3)
    stage_variant: str = "B1"  # "B1" (Beck) oder "A"
    stage_drops: tuple[float, ...] = (0.10, 0.20, 0.30)  # Investopedia/Morningstar; Beck
    tranche_shares: tuple[float, ...] = (0.25, 0.50, 1.00)  # Anteil vom Cash je Stufe; Annahme
    leverage_set: tuple[int, ...] = (3, 5, 10)  # Hebel je Stufe; Betreuer
    high_window_days: int = 252  # Handelstage für 52W-Hoch; George & Hwang 2004

    # --- VIX-Signal (SPEC 5.4)
    vix_filter: str = "Y2"  # "none", "Y1", "Y2", "Y3"; Connors & Alvarez 2008
    vix_spike_level: float = 30.0  # X; Haghani & White 2026
    vix_sma_days: int = 10  # Connors & Alvarez 2008
    vix_drop_from_peak: float = 0.25  # Y, nur Variante Y1; Annahme
    vix_spike_lookback_days: int = 20  # Annahme

    # --- Regime (SPEC 5.5)
    regime_filter_entry: bool = False
    regime_window_days: int = 60  # Annahme
    regime_blocked_for_entry: tuple[str, ...] = ("dispersion",)  # Annahme
    # Grenzen für den z-Wert von VIXEQ/VIX. In Krisen steigt die Korrelation der Einzelwerte,
    # der Index-VIX steigt stärker als VIXEQ -> Verhältnis und z-Wert FALLEN (SPEC-Änderung 1).
    # -1.5 entspricht der 1.5σ-Grenze des Regime Detectors (gespiegelt), Rest Annahmen.
    regime_systemic_below: float = -1.5  # z < -1.5            -> systemic
    regime_elevated_below: float = -1.0  # -1.5 <= z < -1.0    -> elevated
    regime_dispersion_from: float = 1.0  # -1.0 <= z < 1.0 normal, z >= 1.0 -> dispersion
    # Glättung: ein neues Regime gilt erst, wenn es so viele Handelstage in Folge besteht
    regime_confirm_days: int = 5  # SPEC-Änderung 2; Annahme

    # --- KO-Zertifikat (SPEC 6)
    financing_rate: float = 0.0745  # p. a.; HSBC-Produktseite

    # --- Ausstieg (SPEC 7)
    exit_rules: tuple[str, ...] = ("E1", "E3")  # Betreuer
    exit_leverage_threshold: float = 2.0  # E1; Betreuer
    trailing_stop_pct: float = 0.10  # E2; Kaminski & Lo 2014
    exit_time_limit_months: int = 18  # E3; Betreuer
    # E3: nach exit_time_limit_months halten, solange das Regime in dieser Liste ist,
    # sonst verkaufen (auch bei "unknown"). SPEC-Änderung 3; Annahme
    exit_time_hold_regimes: tuple[str, ...] = ("systemic",)

    # --- Kosten und Steuern (SPEC 8)
    fee_per_order: float = 1.0  # USD; Betreuer
    spread_pct: float = 0.001  # Annahme
    tax_rate: float = 0.26375  # § 32d EStG + SolZG
    tax_allowance: float = 1000.0  # § 20 Abs. 9 EStG

    # --- Zeitraum
    backtest_start: date = date(2014, 1, 1)
    backtest_end: date | None = None  # None = bis heute
