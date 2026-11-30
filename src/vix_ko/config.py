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
