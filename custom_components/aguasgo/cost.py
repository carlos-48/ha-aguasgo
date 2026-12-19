"""Water cost statistics: a fixed price per m³ or the real invoice amounts.

Home Assistant only accepts a separate cost statistic for external statistics
(no fixed price or price entity), so the cost is imported hour by hour next to
the consumption statistic.

With invoices, the total of each invoice (fixed fees and taxes included) is
spread over the hours of its billing period in proportion to the water used in
each hour, so every period adds up to its invoice. Hours not invoiced yet are
estimated with the configured price or, without one, with the average price of
the closest invoice; they are recalculated when the invoice arrives.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING

from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)

from aguasgo.const import LOCAL_TZ

from .const import COST_MODE_FIXED, COST_MODE_INVOICES, DOMAIN

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from datetime import date

    from aguasgo import BilledReading, Invoice

CURRENCY = "EUR"

type HourValue = tuple[datetime, float]
"""Start of an hour (UTC) and a value for that hour."""

_NAMES: dict[str, str] = {
    "ca": "Cost de l'aigua {reference}",
    "en": "Water cost {reference}",
    "es": "Coste del agua {reference}",
}


def cost_statistic_id(site_id: str, reference: str) -> str:
    """Return the external statistic ID of a contract's water cost."""
    slug = re.sub(r"[^a-z0-9]+", "_", f"{site_id}_{reference}".lower()).strip("_")
    return f"{DOMAIN}:{slug}_cost"


def cost_statistic_name(reference: str, language: str) -> str:
    """Return the cost statistic name in the Home Assistant language."""
    template = _NAMES.get(language.split("-", maxsplit=1)[0].lower(), _NAMES["en"])
    return template.format(reference=reference)


def cost_metadata(site_id: str, reference: str, language: str) -> StatisticMetaData:
    """Return the metadata of a contract's cost statistic."""
    return StatisticMetaData(
        mean_type=StatisticMeanType.NONE,
        has_sum=True,
        name=cost_statistic_name(reference, language),
        source=DOMAIN,
        statistic_id=cost_statistic_id(site_id, reference),
        unit_class=None,
        unit_of_measurement=CURRENCY,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoicedPeriod:
    """A billing period with its invoiced amount."""

    start: datetime
    end: datetime
    amount: float
    price: float | None
    """Average price (amount / billed m³), when the billed volume is known."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Tariff:
    """How to turn hourly litres into money."""

    mode: str
    price: float | None = None
    """Price per m³: the fixed price, or the estimate for hours not invoiced yet."""
    periods: tuple[InvoicedPeriod, ...] = ()
    _starts: tuple[datetime, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Index the periods by start."""
        object.__setattr__(self, "_starts", tuple(p.start for p in self.periods))

    @property
    def signature(self) -> str:
        """Fingerprint of everything that affects the cost of past hours."""
        payload = [
            self.mode,
            self.price,
            [(p.start.isoformat(), p.end.isoformat(), round(p.amount, 2)) for p in self.periods],
        ]
        return hashlib.sha256(json.dumps(payload).encode()).hexdigest()[:16]

    def period_index(self, moment: datetime) -> int | None:
        """Return the index of the invoiced period containing ``moment``."""
        index = bisect.bisect_right(self._starts, moment) - 1
        if index >= 0 and moment < self.periods[index].end:
            return index
        return None

    def estimate_price(self, moment: datetime) -> float:
        """Price per m³ for an hour without invoice."""
        if self.price is not None:
            return self.price
        priced = [p for p in self.periods if p.price is not None]
        if not priced:
            return 0.0

        def distance(period: InvoicedPeriod) -> timedelta:
            if moment < period.start:
                return period.start - moment
            return max(moment - period.end, timedelta(0))

        nearest = min(priced, key=distance)
        assert nearest.price is not None  # noqa: S101 - filtered above
        return nearest.price


def _local_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, LOCAL_TZ).astimezone(UTC)


MAX_INVOICE_DELAY = timedelta(days=60)
"""Longest time between a billed reading and its invoice when matching by date."""

_NOT_CONSUMPTION = ("ALTA",)
"""Invoice concepts that are not consumption (e.g. the connection fee)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceMatch:
    """Invoiced billing periods and how the invoices were matched."""

    periods: tuple[InvoicedPeriod, ...]
    by_period: int
    """Invoices matched by their billing period (e.g. ``2026 6º Bimestre``)."""
    by_date: int
    """Invoices matched by date (billing period not recognized)."""
    unmatched: int
    """Consumption invoices that could not be matched."""
    period_days: int | None
    """Typical length of a billing period (monthly ≈ 30, bimonthly ≈ 61, quarterly ≈ 91)."""


def match_invoices(billed: Iterable[BilledReading], invoices: Iterable[Invoice]) -> InvoiceMatch:
    """Match invoices with the billing periods delimited by billed meter readings.

    A period runs from the day of the previous billed reading to the day of its
    own reading, whatever the billing frequency (monthly, bimonthly, quarterly).
    An invoice is matched by its billing period when the site states one in a
    recognized format; otherwise by date, with the last billed reading taken at
    most ``MAX_INVOICE_DELAY`` before the invoice was issued. Invoices of the same
    period (e.g. corrections) are added up; the connection fee is ignored.
    """
    readings = sorted(billed, key=lambda reading: reading.read_on)
    keys = {reading.period for reading in readings[1:]}
    amounts: dict[str, float] = {}
    by_period, dated, unmatched = 0, [], 0
    for invoice in invoices:
        if invoice.billing_period and invoice.billing_period in keys:
            amounts[invoice.billing_period] = (
                amounts.get(invoice.billing_period, 0.0) + invoice.amount_eur
            )
            by_period += 1
        elif not invoice.concept.upper().startswith(_NOT_CONSUMPTION):
            dated.append(invoice)
    by_date = 0
    keyed = set(amounts)
    first_end = readings[1].read_on if len(readings) > 1 else None
    for invoice in dated:
        if first_end is None or invoice.issued_on < first_end:
            continue  # older than the billed readings served by the site
        candidates = [
            reading
            for reading in readings[1:]
            if reading.read_on <= invoice.issued_on
            and invoice.issued_on - reading.read_on <= MAX_INVOICE_DELAY
            and reading.period not in keyed
        ]
        if not candidates:
            unmatched += 1
            continue
        key = candidates[-1].period
        amounts[key] = amounts.get(key, 0.0) + invoice.amount_eur
        by_date += 1
    periods: list[InvoicedPeriod] = []
    lengths: list[int] = []
    for previous, current in pairwise(readings):
        start, end = _local_midnight(previous.read_on), _local_midnight(current.read_on)
        if end <= start:
            continue
        lengths.append((current.read_on - previous.read_on).days)
        if (amount := amounts.get(current.period)) is None:
            continue
        price = amount / current.consumption_m3 if current.consumption_m3 > 0 else None
        periods.append(InvoicedPeriod(start=start, end=end, amount=amount, price=price))
    return InvoiceMatch(
        periods=tuple(periods),
        by_period=by_period,
        by_date=by_date,
        unmatched=unmatched,
        period_days=sorted(lengths)[len(lengths) // 2] if lengths else None,
    )


def invoiced_periods(
    billed: Iterable[BilledReading], invoices: Iterable[Invoice]
) -> tuple[InvoicedPeriod, ...]:
    """Return the invoiced billing periods (see ``match_invoices``)."""
    return match_invoices(billed, invoices).periods


def hourly_costs(hours: Sequence[HourValue], tariff: Tariff) -> list[HourValue]:
    """Return the cost of each hour (``hours`` holds litres, sorted by start)."""
    if tariff.mode == COST_MODE_FIXED:
        price = tariff.price or 0.0
        return [(start, liters / 1000 * price) for start, liters in hours]
    if tariff.mode != COST_MODE_INVOICES:
        return []
    indexes = [tariff.period_index(start) for start, _ in hours]
    totals: dict[int, float] = {}
    first_hour: dict[int, datetime] = {}
    for (start, liters), index in zip(hours, indexes, strict=True):
        if index is not None:
            totals[index] = totals.get(index, 0.0) + liters
            first_hour.setdefault(index, start)
    costs: list[HourValue] = []
    for (start, liters), index in zip(hours, indexes, strict=True):
        if index is None:
            costs.append((start, liters / 1000 * tariff.estimate_price(start)))
            continue
        period = tariff.periods[index]
        if totals[index] > 0:
            costs.append((start, period.amount * liters / totals[index]))
        else:  # nothing used: the whole invoice goes to the first hour
            costs.append((start, period.amount if start == first_hour[index] else 0.0))
    return costs


def build_cost_statistics(costs: Iterable[HourValue], start_sum: float) -> list[StatisticData]:
    """Turn hourly costs into cumulative statistic rows."""
    rows: list[StatisticData] = []
    total = start_sum
    for start, cost in costs:
        total += cost
        rows.append(StatisticData(start=start, state=round(cost, 6), sum=round(total, 6)))
    return rows
