"""Tests for the one-time synchronization with the website."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from aguasgo import HourlyConsumption, HourlyReading

from custom_components.aguasgo.web import (
    BillingArchive,
    ContractNotMatchedError,
    MeterAnchor,
    WebStore,
    async_collect,
    match_contract,
    session_store_key,
)

from .conftest import BILLED, CONTRACT, INVOICES, REFERENCE, UNIQUE_ID

if TYPE_CHECKING:
    from unittest.mock import MagicMock

    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant

OTHER = replace(CONTRACT, reference="99/001", address="AV. OTRA, 7")
APP = replace(CONTRACT, reference="S0123ABCDEF", address="c/ falsa  123", selection_code="")


def test_match_contract() -> None:
    assert match_contract([OTHER], APP, None) is OTHER
    assert match_contract([OTHER, CONTRACT], APP, None) is CONTRACT
    assert match_contract([OTHER, CONTRACT], APP, "99/001") is OTHER
    for contracts, reference in (
        ([], None),
        ([CONTRACT, replace(CONTRACT, reference="2/2")], None),
        ([OTHER, CONTRACT], "1/1"),
    ):
        with pytest.raises(ContractNotMatchedError):
            match_contract(contracts, APP, reference)


async def test_collect(
    hass: HomeAssistant, mock_web: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(datetime(2026, 12, 19, 10, 30, tzinfo=UTC))
    start = datetime(2026, 12, 19, 7, tzinfo=UTC)
    mock_web.get_hourly_consumption.side_effect = None
    mock_web.get_hourly_consumption.return_value = HourlyConsumption(
        readings=(
            HourlyReading(start=start, consumption_liters=33.0, meter_reading_m3=405.368),
            # The newest hour has not ended: its consumption still grows.
            HourlyReading(
                start=start + timedelta(hours=1), consumption_liters=1.0, meter_reading_m3=405.401
            ),
        )
    )
    snapshot = await async_collect(mock_web, APP, None)
    assert snapshot.contract.reference == REFERENCE
    assert snapshot.meter == MeterAnchor(start=start, reading_m3=405.401)
    assert MeterAnchor.from_dict(snapshot.meter.to_dict()) == snapshot.meter
    assert snapshot.archive.billed == tuple(BILLED)
    # The account's selected contract is never touched when there is only one.
    mock_web.select_contract.assert_not_called()

    mock_web.get_contracts.return_value = [OTHER, CONTRACT]
    mock_web.get_hourly_consumption.return_value = HourlyConsumption(readings=())
    snapshot = await async_collect(mock_web, APP, None)
    assert snapshot.meter is None
    mock_web.select_contract.assert_awaited_once_with(CONTRACT)


def test_archive_merges() -> None:
    old = BillingArchive(billed=tuple(BILLED), invoices=tuple(INVOICES))
    later = replace(BILLED[-1], read_on=date(2027, 1, 1), period="2027/1")
    invoice = replace(INVOICES[-1], issued_on=date(2027, 1, 4), billing_period="2027/1")
    # Years later the website no longer lists the oldest periods.
    updated = old.updated_with(BillingArchive(billed=(later,), invoices=(invoice,)))
    assert updated.billed == (*BILLED, later)
    assert updated.invoices == (*INVOICES, invoice)
    # A newer copy that lists the same periods replaces them.
    assert old.updated_with(old) == old
    assert old.updated_with(BillingArchive()) == old
    # The app only adds what is newer.
    assert old.merged_billed([*BILLED, later]) == [*BILLED, later]
    assert old.merged_invoices([*INVOICES, invoice]) == [*INVOICES, invoice]
    same_day = replace(INVOICES[-1], amount_eur=-5.0)
    assert old.merged_invoices([*INVOICES, same_day]) == [*INVOICES, same_day]
    assert BillingArchive().merged_invoices(INVOICES) == INVOICES


@pytest.mark.parametrize("data", [{"cookies": {}}, {"base_url": "x", "authenticated_at": "x"}])
async def test_invalid_stored_session(
    hass: HomeAssistant, hass_storage: dict[str, Any], data: dict[str, Any]
) -> None:
    key = session_store_key(UNIQUE_ID)
    assert "user@example.com" not in key
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": data}
    store = WebStore(hass, UNIQUE_ID)
    assert await store.async_load_session() is None
    assert await store.async_load_archive() == BillingArchive()
