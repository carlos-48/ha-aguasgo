"""Tests for the cost calculation (pure functions)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from aguasgo import BilledReading, Invoice

from custom_components.aguasgo.const import COST_MODE_FIXED, COST_MODE_INVOICES, COST_MODE_NONE
from custom_components.aguasgo.cost import (
    InvoicedPeriod,
    Tariff,
    build_cost_statistics,
    cost_metadata,
    cost_statistic_id,
    cost_statistic_name,
    hourly_costs,
    invoiced_periods,
    match_invoices,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _billed(day: date, period: str, m3: float) -> BilledReading:
    return BilledReading(
        read_on=day,
        period=period,
        consumption_m3=m3,
        meter_reading_m3=100.0,
        reading_type="Real",
        remarks=None,
    )


def _invoice(
    period: str | None,
    amount: float,
    *,
    concept: str | None = None,
    issued: date = date(2026, 3, 1),
) -> Invoice:
    return Invoice(
        number="N",
        concept=concept or period or "ALTA",
        billing_period=period,
        issued_on=issued,
        amount_eur=amount,
        status="Pagado",
    )


def _hours(start: datetime, liters: list[float]) -> list[tuple[datetime, float]]:
    return [(start + timedelta(hours=n), value) for n, value in enumerate(liters)]


def test_invoiced_periods() -> None:
    billed = [
        _billed(date(2026, 3, 1), "2026/2", 10),
        _billed(date(2026, 1, 1), "2026/1", 12),
        _billed(date(2026, 5, 1), "2026/3", 0),
        _billed(date(2026, 5, 1), "2026/9", 1),  # same day: empty period
    ]
    invoices = [
        _invoice(None, 84.86),
        _invoice("2026/1", 60.0),  # first reading: start unknown, ignored
        _invoice("2026/2", 50.0),
        _invoice("2026/2", -5.0),  # correction
        _invoice("2026/3", 40.0),
        _invoice("2026/9", 1.0),
    ]
    periods = invoiced_periods(billed, invoices)
    assert [(p.start, p.end, p.amount, p.price) for p in periods] == [
        (datetime(2025, 12, 31, 23, tzinfo=UTC), datetime(2026, 2, 28, 23, tzinfo=UTC), 45.0, 4.5),
        (datetime(2026, 2, 28, 23, tzinfo=UTC), datetime(2026, 4, 30, 22, tzinfo=UTC), 40.0, None),
    ]


def test_fixed_price() -> None:
    tariff = Tariff(mode=COST_MODE_FIXED, price=2.0)
    assert hourly_costs(_hours(T0, [1000.0, 500.0]), tariff) == [
        (T0, 2.0),
        (T0 + timedelta(hours=1), 1.0),
    ]
    assert hourly_costs(_hours(T0, [1000.0]), Tariff(mode=COST_MODE_FIXED)) == [(T0, 0.0)]
    assert hourly_costs(_hours(T0, [1.0]), Tariff(mode=COST_MODE_NONE)) == []


def _period(start: int, end: int, amount: float, price: float | None) -> InvoicedPeriod:
    return InvoicedPeriod(
        start=T0 + timedelta(hours=start),
        end=T0 + timedelta(hours=end),
        amount=amount,
        price=price,
    )


def test_invoice_amounts_spread_by_consumption() -> None:
    tariff = Tariff(
        mode=COST_MODE_INVOICES,
        periods=(_period(2, 5, 30.0, 3.0), _period(5, 7, 10.0, None), _period(8, 9, 6.0, 5.0)),
    )
    hours = _hours(T0, [100.0, 0.0, 10.0, 0.0, 20.0, 0.0, 0.0, 1000.0, 0.0, 1000.0])
    costs = dict(hourly_costs(hours, tariff))
    assert costs[T0 + timedelta(hours=2)] == pytest.approx(10.0)
    assert costs[T0 + timedelta(hours=3)] == 0
    assert costs[T0 + timedelta(hours=4)] == pytest.approx(20.0)
    # Nothing used in the period: the whole invoice goes to its first hour.
    assert costs[T0 + timedelta(hours=5)] == 10.0
    assert costs[T0 + timedelta(hours=6)] == 0
    # Outside invoiced periods: average price of the closest invoice.
    assert costs[T0] == pytest.approx(0.3)  # 100 L at 3 €/m³
    assert costs[T0 + timedelta(hours=7)] == pytest.approx(5.0)  # closer to the 5 €/m³ one
    assert costs[T0 + timedelta(hours=9)] == pytest.approx(5.0)
    assert sum(costs.values()) == pytest.approx(30 + 10 + 6 + 0.3 + 5 + 5)


def test_invoice_estimates() -> None:
    periods = (_period(0, 1, 1.0, 4.0),)
    manual = Tariff(mode=COST_MODE_INVOICES, price=2.0, periods=periods)
    assert hourly_costs(_hours(T0 + timedelta(hours=5), [500.0]), manual)[0][1] == 1.0
    unpriced = Tariff(mode=COST_MODE_INVOICES, periods=(_period(0, 1, 1.0, None),))
    assert hourly_costs(_hours(T0 + timedelta(hours=5), [500.0]), unpriced)[0][1] == 0.0
    empty = Tariff(mode=COST_MODE_INVOICES)
    assert empty.period_index(T0) is None
    assert empty.estimate_price(T0) == 0.0


def test_signature() -> None:
    base = Tariff(mode=COST_MODE_INVOICES, periods=(_period(0, 1, 1.0, None),))
    same = Tariff(mode=COST_MODE_INVOICES, periods=(_period(0, 1, 1.0, None),))
    assert base.signature == same.signature
    assert base == same
    other_amount = Tariff(mode=COST_MODE_INVOICES, periods=(_period(0, 1, 2.0, None),))
    other_price = Tariff(mode=COST_MODE_INVOICES, price=1.0, periods=base.periods)
    assert len({base.signature, other_amount.signature, other_price.signature}) == 3


def test_statistics_rows_and_metadata() -> None:
    rows = build_cost_statistics([(T0, 1.5), (T0 + timedelta(hours=1), 0.25)], 10.0)
    assert [(r["start"], r["state"], r["sum"]) for r in rows] == [
        (T0, 1.5, 11.5),
        (T0 + timedelta(hours=1), 0.25, 11.75),
    ]
    assert cost_statistic_id("emivasa", "1234/001") == "aguasgo:emivasa_1234_001_cost"
    assert cost_statistic_name("1/2", "es") == "Coste del agua 1/2"
    assert cost_statistic_name("1/2", "ca") == "Cost de l'aigua 1/2"
    assert cost_statistic_name("1/2", "de") == "Water cost 1/2"
    meta = cost_metadata("emivasa", "1/2", "es-ES")
    assert meta["unit_of_measurement"] == "EUR"
    assert meta["has_sum"] is True
    assert meta["statistic_id"] == "aguasgo:emivasa_1_2_cost"


def test_monthly_invoices_matched_by_date() -> None:
    """Unknown concept formats (e.g. monthly invoices) are matched by date."""
    billed = [
        _billed(date(2026, 1, 5), "2026/1", 5),
        _billed(date(2026, 2, 5), "2026/2", 6),
        _billed(date(2026, 3, 5), "2026/3", 4),
    ]
    invoices = [
        _invoice(None, 99.0, concept="ALTA", issued=date(2026, 2, 6)),
        _invoice(None, 1.0, concept="Enero 2025", issued=date(2025, 2, 1)),  # before history
        _invoice(None, 20.0, concept="Febrero 2026", issued=date(2026, 2, 15)),
        _invoice(None, 18.0, concept="Marzo 2026", issued=date(2026, 3, 20)),
        _invoice(None, 7.0, concept="Mayo 2026", issued=date(2026, 6, 1)),  # too late
    ]
    match = match_invoices(billed, invoices)
    assert [(p.amount, p.price) for p in match.periods] == [(20.0, 20 / 6), (18.0, 4.5)]
    assert (match.by_period, match.by_date, match.unmatched) == (0, 2, 1)
    assert match.period_days == 31


def test_quarterly_invoices_matched_by_period() -> None:
    billed = [
        _billed(date(2026, 1, 10), "2026/1", 5),
        _billed(date(2026, 4, 10), "2026/2", 30),
    ]
    invoices = [
        _invoice("2026/2", 90.0, concept="2026 2º Trimestre", issued=date(2026, 4, 20)),
        _invoice(None, -10.0, concept="Rectificativa", issued=date(2026, 4, 25)),
    ]
    match = match_invoices(billed, invoices)
    # The correction is not matched by date: its period already has an invoice.
    assert [(p.amount, p.price) for p in match.periods] == [(90.0, 3.0)]
    assert (match.by_period, match.by_date, match.unmatched) == (1, 0, 1)
    assert match.period_days == 90


def test_match_without_billed_readings() -> None:
    match = match_invoices([], [_invoice("2026/2", 9.0, concept="Febrero")])
    assert match.periods == ()
    assert match.period_days is None
    assert (match.by_period, match.by_date, match.unmatched) == (0, 0, 0)
