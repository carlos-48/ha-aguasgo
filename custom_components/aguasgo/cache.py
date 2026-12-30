"""Data of the last successful refresh, to start without asking the company again."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.storage import Store

from aguasgo import CurrentPeriod, HourlyReading, Invoice

from .const import CACHE_STORE_VERSION, DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True, kw_only=True)
class CachedData:
    """What the entities show and is not in the statistics (no address in it)."""

    contract_key: str
    settings: str
    """Fingerprint of the version and options in use: others need a refresh."""
    refreshed_at: datetime
    reference: str
    status: str
    latest: HourlyReading | None
    total_liters: float
    alarms: tuple[str, ...]
    period: CurrentPeriod | None
    invoices: tuple[Invoice, ...] | None
    """``None`` if the billing data was never read."""
    billing_read_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation (without invoice numbers)."""

        def plain(value: object) -> object:
            if isinstance(value, date):  # also datetimes
                return value.isoformat()
            if isinstance(value, dict):
                return {key: plain(item) for key, item in value.items()}
            if isinstance(value, list | tuple):
                return [plain(item) for item in value]
            return value

        data = asdict(self)
        for invoice in data["invoices"] or ():
            del invoice["number"]
        result = plain(data)
        assert isinstance(result, dict)  # noqa: S101 - for the type checker
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CachedData:
        """Build the data from ``to_dict`` output.

        Raises:
            KeyError, TypeError, ValueError: if it was written by another version.

        """

        def day(value: str | None) -> date | None:
            return date.fromisoformat(value) if value else None

        latest, period, invoices = data["latest"], data["period"], data["invoices"]
        read_at = data["billing_read_at"]
        return cls(
            contract_key=data["contract_key"],
            settings=data["settings"],
            refreshed_at=datetime.fromisoformat(data["refreshed_at"]),
            reference=data["reference"],
            status=data["status"],
            latest=HourlyReading(**{**latest, "start": datetime.fromisoformat(latest["start"])})
            if latest
            else None,
            total_liters=float(data["total_liters"]),
            alarms=tuple(data["alarms"]),
            period=CurrentPeriod(
                **{
                    **period,
                    "start": date.fromisoformat(period["start"]),
                    "end": date.fromisoformat(period["end"]),
                    "next_reading_on": day(period["next_reading_on"]),
                    "next_invoice_on": day(period["next_invoice_on"]),
                }
            )
            if period
            else None,
            invoices=None
            if invoices is None
            else tuple(
                Invoice(**{**row, "number": "", "issued_on": date.fromisoformat(row["issued_on"])})
                for row in invoices
            ),
            billing_read_at=datetime.fromisoformat(read_at) if read_at else None,
        )


def cache_store_key(unique_id: str) -> str:
    """Return the storage key of an account's cached data."""
    return f"{DOMAIN}.cache_{hashlib.sha256(unique_id.encode()).hexdigest()[:16]}"


class DataCache:
    """Keep the data of the last successful refresh of one account."""

    def __init__(self, hass: HomeAssistant, unique_id: str) -> None:
        """Initialize the store."""
        self._store: Store[dict[str, Any]] = Store(
            hass, CACHE_STORE_VERSION, cache_store_key(unique_id), private=True
        )

    async def async_load(self) -> CachedData | None:
        """Return the cached data, if there is any and it can be used."""
        if not (data := await self._store.async_load()):
            return None
        try:
            return CachedData.from_dict(data)
        except KeyError, TypeError, ValueError:
            _LOGGER.debug("Ignoring the cached data of another version")
            return None

    async def async_save(self, data: CachedData) -> None:
        """Replace the cached data."""
        await self._store.async_save(data.to_dict())

    async def async_remove(self) -> None:
        """Delete the cached data."""
        await self._store.async_remove()
