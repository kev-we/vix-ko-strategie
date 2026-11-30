"""Tests für certificate.py (SPEC 6). Rechenweg steht jeweils im Kommentar."""

import math

import pandas as pd
import pytest

from vix_ko.certificate import KnockOutCertificate, value_history

ENTRY_DATE = pd.Timestamp("2024-01-02")
NO_FINANCING = 0.0


def buy(leverage, entry_price=100.0, stake=1000.0, financing_rate=NO_FINANCING):
    return KnockOutCertificate.buy(ENTRY_DATE, entry_price, leverage, stake, financing_rate)


# ----------------------------------------------------------- Basispreis


@pytest.mark.parametrize(
    "leverage, expected_base_price",
    [
        (3, 100 * (1 - 1 / 3)),  # 66.67
        (5, 80.0),  # 100 * (1 - 1/5)
        (10, 90.0),  # 100 * (1 - 1/10)
    ],
)
def test_initial_base_price(leverage, expected_base_price):
    certificate = buy(leverage)

    assert certificate.initial_base_price == pytest.approx(expected_base_price)
    assert certificate.base_price(ENTRY_DATE) == pytest.approx(expected_base_price)


def test_base_price_after_one_year_grows_with_financing_rate():
    certificate = buy(5, financing_rate=0.0745)

    one_year_later = ENTRY_DATE + pd.Timedelta(days=365)

    # 80 * 1.0745 = 85.96
    assert certificate.base_price(one_year_later) == pytest.approx(80 * 1.0745)


def test_base_price_after_half_year():
    certificate = buy(5, financing_rate=0.0745)

    half_year_later = ENTRY_DATE + pd.Timedelta(days=182)

    assert certificate.base_price(half_year_later) == pytest.approx(80 * 1.0745 ** (182 / 365))


# ------------------------------------------------------- Anzahl und Wert


def test_value_at_entry_equals_stake():
    certificate = buy(5, stake=1000.0)

    # units = 1000 / (100 - 80) = 50 -> Wert = 50 * (100 - 80) = 1000
    assert certificate.units == pytest.approx(50)
    assert certificate.value(100.0, ENTRY_DATE) == pytest.approx(1000.0)


@pytest.mark.parametrize("leverage", [3, 5, 10])
def test_value_after_ten_percent_rise_gains_leverage_times_ten_percent(leverage):
    certificate = buy(leverage, stake=1000.0)

    value = certificate.value(110.0, ENTRY_DATE)  # gleicher Tag -> keine Finanzierungskosten

    # Gewinn = units * 10 = 1000 / (100/L) * 10 = 1000 * L * 10 %
    assert value == pytest.approx(1000.0 * (1 + leverage * 0.10))


def test_financing_costs_reduce_value_at_constant_price():
    certificate = buy(5, stake=1000.0, financing_rate=0.0745)

    value_after_one_year = certificate.value(100.0, ENTRY_DATE + pd.Timedelta(days=365))

    # 50 * (100 - 85.96) = 702 -> knapp 30 % Verlust bei gleichem Kurs
    assert value_after_one_year == pytest.approx(50 * (100 - 80 * 1.0745))


def test_value_is_never_negative():
    certificate = buy(5)

    assert certificate.value(70.0, ENTRY_DATE) == 0.0


def test_leverage_must_be_above_one():
    with pytest.raises(ValueError):
        buy(1)


# ------------------------------------------------------------- Knock-out


@pytest.mark.parametrize("leverage", [3, 5, 10])
def test_knockout_when_low_reaches_minus_one_over_leverage(leverage):
    certificate = buy(leverage)
    knockout_price = 100 * (1 - 1 / leverage)  # -1/L vom Kaufkurs

    assert not certificate.check_knockout(ENTRY_DATE, knockout_price + 0.01)
    assert certificate.check_knockout(ENTRY_DATE, knockout_price)  # "<=" -> genau auf der Barriere
    assert certificate.is_knocked_out


def test_value_stays_zero_after_knockout_even_if_price_recovers():
    certificate = buy(5)
    certificate.check_knockout(ENTRY_DATE, 79.0)

    later = ENTRY_DATE + pd.Timedelta(days=30)

    assert certificate.value(150.0, later) == 0.0
    assert certificate.knockout_date == ENTRY_DATE
    assert not certificate.check_knockout(later, 50.0)  # zweites KO wird nicht gemeldet


def test_knockout_barrier_rises_with_financing():
    certificate = buy(5, financing_rate=0.0745)
    one_year_later = ENTRY_DATE + pd.Timedelta(days=365)

    # Tagestief 85: am Kauftag weit über 80, nach einem Jahr unter dem Basispreis 85.96
    assert certificate.check_knockout(one_year_later, 85.0)


# ---------------------------------------------------------- Effektiver Hebel


@pytest.mark.parametrize("leverage", [3, 5, 10])
def test_effective_leverage_at_entry_equals_leverage(leverage):
    assert buy(leverage).effective_leverage(100.0, ENTRY_DATE) == pytest.approx(leverage)


def test_effective_leverage_rises_when_price_falls():
    certificate = buy(5)

    # 95 / (95 - 80) = 6.33  >  5  >  110 / (110 - 80) = 3.67
    assert certificate.effective_leverage(95.0, ENTRY_DATE) == pytest.approx(95 / 15)
    assert certificate.effective_leverage(110.0, ENTRY_DATE) == pytest.approx(110 / 30)


def test_effective_leverage_is_infinite_at_or_below_base_price():
    assert math.isinf(buy(5).effective_leverage(80.0, ENTRY_DATE))


# -------------------------------------------------------------- Verlauf


def test_value_history_checks_knockout_with_low_before_valuing_at_close():
    prices = pd.DataFrame(
        {
            "low": [99.0, 85.0, 79.5, 95.0],
            "close": [100.0, 90.0, 85.0, 100.0],  # Tag 3 schließt über 80, Tief war aber darunter
        },
        index=pd.bdate_range(ENTRY_DATE, periods=4),
    )
    certificate = buy(5, stake=1000.0)

    history = value_history(certificate, prices)

    assert history["value"].tolist()[:2] == pytest.approx([1000.0, 500.0])  # 50 * (90-80) = 500
    assert history["knocked_out_today"].tolist() == [False, False, True, False]
    assert history["value"].iloc[2] == 0.0  # KO trotz Schlusskurs 85 > 80
    assert history["value"].iloc[3] == 0.0  # bleibt wertlos
