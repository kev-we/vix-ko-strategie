"""Plausibilitätschecks mit ECHTEN Marktdaten aus data/market.db.

Diese Tests laufen nur, wenn die Datenbank existiert (also nach "Daten aktualisieren").
Ohne Datenbank werden sie übersprungen, damit die übrigen Tests offline funktionieren.
"""

from contextlib import closing

import pandas as pd
import pytest

from vix_ko import database, indicators
from vix_ko.config import DataSettings, StrategyParams

settings = DataSettings()

pytestmark = pytest.mark.skipif(
    not settings.database_path.exists(), reason="data/market.db fehlt – erst Daten laden"
)


@pytest.fixture(scope="module")
def real_indicators():
    with closing(database.connect(settings.database_path)) as connection:
        sp500, vix, vixeq = (
            database.read_daily_prices(connection, ticker) for ticker in ("^GSPC", "^VIX", "^VIXEQ")
        )
    return indicators.compute_indicators(sp500, vix, vixeq, StrategyParams())


def test_corona_crash_march_2020_is_systemic(real_indicators):
    # Crash-Phase vom 28.02. (5. Tag in Folge mit z < -1.5) bis zum Kurstief am 23.03.2020
    crash_phase = real_indicators.loc["2020-02-28":"2020-03-23", "regime"]
    assert (crash_phase == "systemic").all()

    # Im ganzen März ist systemic das häufigste Regime. Ab 24.03. "elevated", weil das
    # 60-Tage-Fenster die Krise schon teilweise im Mittelwert enthält.
    assert real_indicators.loc["2020-03", "regime"].value_counts().idxmax() == "systemic"


def test_tariff_shock_april_2025_is_systemic(real_indicators):
    assert real_indicators.loc["2025-04-07", "regime"] == "systemic"  # Tag des Tagestiefs


def test_crises_have_negative_z_score(real_indicators):
    for crisis_day in ["2020-03-16", "2024-08-05", "2025-04-04"]:
        assert real_indicators.loc[crisis_day, "regime_z"] < -1.0, crisis_day
