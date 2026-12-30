"""One-time synchronization with the virtual office website.

The mobile app API keeps the integration connected, but it does not report the
meter index, encrypts the contract reference and lists fewer invoices. The
website has all of that, at the price of an e-mailed code per login. So the
website is only used right after the user enters a code (setup, reauthentication
or reconfiguration): it is never needed to stay connected, and its session
ending is never a reason to ask the user for anything.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from aguasgo import AguasGoClient, AguasGoError, BilledReading, Contract, Invoice, SessionState
from aguasgo.const import LOCAL_TZ

from .const import (
    ARCHIVE_STORE_VERSION,
    DOMAIN,
    HISTORY_STORE_VERSION,
    SESSION_STORE_VERSION,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

_METER_WINDOW_DAYS = 13
"""Days searched for the latest hour with a meter index (one request)."""


class ContractNotMatchedError(AguasGoError):
    """None of the website's contracts is clearly the one selected in the app."""


@dataclass(frozen=True, slots=True, kw_only=True)
class MeterAnchor:
    """A meter index read from the website at the end of a known hour.

    The index at any other time is this one plus the consumption in between.
    """

    start: datetime
    """Start of the hour (UTC)."""
    reading_m3: float
    """Meter index at the end of that hour."""

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {"start": self.start.isoformat(), "reading_m3": self.reading_m3}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MeterAnchor:
        """Build an anchor from ``to_dict`` output."""
        return cls(
            start=datetime.fromisoformat(data["start"]), reading_m3=float(data["reading_m3"])
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class BillingArchive:
    """Billed readings and invoices read from the website."""

    billed: tuple[BilledReading, ...] = ()
    invoices: tuple[Invoice, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation (without invoice numbers)."""
        return {
            "billed": [
                {
                    "read_on": reading.read_on.isoformat(),
                    "period": reading.period,
                    "consumption_m3": reading.consumption_m3,
                }
                for reading in self.billed
            ],
            "invoices": [
                {
                    "issued_on": invoice.issued_on.isoformat(),
                    "concept": invoice.concept,
                    "billing_period": invoice.billing_period,
                    "amount_eur": invoice.amount_eur,
                }
                for invoice in self.invoices
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BillingArchive:
        """Build an archive from ``to_dict`` output."""
        return cls(
            billed=tuple(
                BilledReading(
                    read_on=date.fromisoformat(row["read_on"]),
                    period=row["period"],
                    consumption_m3=row["consumption_m3"],
                    meter_reading_m3=None,
                    reading_type="",
                    remarks=None,
                )
                for row in data["billed"]
            ),
            invoices=tuple(
                Invoice(
                    number="",
                    concept=row["concept"],
                    billing_period=row["billing_period"],
                    issued_on=date.fromisoformat(row["issued_on"]),
                    amount_eur=row["amount_eur"],
                    status="",
                )
                for row in data["invoices"]
            ),
        )

    def updated_with(self, newer: BillingArchive) -> BillingArchive:
        """Replace with a newer website copy, keeping what it no longer lists."""
        first_reading = min((r.read_on for r in newer.billed), default=date.max)
        first_invoice = min((i.issued_on for i in newer.invoices), default=date.max)
        return BillingArchive(
            billed=(*(r for r in self.billed if r.read_on < first_reading), *newer.billed),
            invoices=(
                *(i for i in self.invoices if i.issued_on < first_invoice),
                *newer.invoices,
            ),
        )

    def merged_billed(self, recent: Iterable[BilledReading]) -> list[BilledReading]:
        """Add the readings the app lists after the archived ones."""
        last = max((r.read_on for r in self.billed), default=date.min)
        return [*self.billed, *(r for r in recent if r.read_on > last)]

    def merged_invoices(self, recent: Iterable[Invoice]) -> list[Invoice]:
        """Add the invoices the app lists after the archived ones."""
        last = max((i.issued_on for i in self.invoices), default=date.min)
        known = {(i.issued_on, round(i.amount_eur, 2)) for i in self.invoices}
        return [
            *self.invoices,
            *(
                i
                for i in recent
                if i.issued_on >= last and (i.issued_on, round(i.amount_eur, 2)) not in known
            ),
        ]


@dataclass(frozen=True, slots=True, kw_only=True)
class WebSnapshot:
    """What the website adds to the app's data."""

    contract: Contract
    meter: MeterAnchor | None
    archive: BillingArchive


def _normalized(text: str) -> str:
    return " ".join("".join(ch if ch.isalnum() else " " for ch in text.casefold()).split())


def match_contract(
    contracts: Sequence[Contract], app_contract: Contract, reference: str | None
) -> Contract:
    """Return the website contract that the app has selected.

    Raises:
        ContractNotMatchedError: there are several and none is clearly the one.

    """
    if len(contracts) == 1:
        return contracts[0]
    if reference is not None:
        candidates = [c for c in contracts if c.reference == reference]
    else:
        address = _normalized(app_contract.address)
        candidates = [c for c in contracts if _normalized(c.address) == address]
    if len(candidates) != 1:
        raise ContractNotMatchedError(f"{len(contracts)} contracts, {len(candidates)} candidates")
    return candidates[0]


async def async_collect(
    client: AguasGoClient, app_contract: Contract, reference: str | None
) -> WebSnapshot:
    """Read the contract, the meter index and the whole billing history."""
    contracts = await client.get_contracts()
    contract = match_contract(contracts, app_contract, reference)
    if len(contracts) > 1:
        await client.select_contract(contract)
    today = dt_util.now(LOCAL_TZ).date()
    recent = await client.get_hourly_consumption(
        today - timedelta(days=_METER_WINDOW_DAYS - 1), today
    )
    meter: MeterAnchor | None = None
    # Not the newest hour: it is published before it ends, so its consumption grows.
    for reading in reversed(recent.readings[:-1]):
        if reading.meter_reading_m3 is not None:
            meter = MeterAnchor(
                start=reading.start,
                reading_m3=round(reading.meter_reading_m3 + reading.consumption_liters / 1000, 4),
            )
            break
    billed = await client.get_billed_readings(today - timedelta(days=5 * 366), today)
    invoices = await client.get_invoices(today - timedelta(days=6 * 366), today)
    return WebSnapshot(
        contract=contract,
        meter=meter,
        archive=BillingArchive(billed=tuple(billed), invoices=tuple(invoices)),
    )


def session_store_key(unique_id: str) -> str:
    """Return the storage key of an account's website session."""
    return f"{DOMAIN}.session_{hashlib.sha256(unique_id.encode()).hexdigest()[:16]}"


def history_store_key(unique_id: str) -> str:
    """Return the storage key of the state of an account's imported history."""
    return f"{DOMAIN}.history_{hashlib.sha256(unique_id.encode()).hexdigest()[:16]}"


def archive_store_key(unique_id: str) -> str:
    """Return the storage key of an account's billing archive."""
    return f"{DOMAIN}.billing_{hashlib.sha256(unique_id.encode()).hexdigest()[:16]}"


class WebStore:
    """Persisted website data of one account.

    The session is only kept while the first history import needs it; the
    billing archive stays, because the app does not list the oldest invoices.
    """

    def __init__(self, hass: HomeAssistant, unique_id: str) -> None:
        """Initialize the stores."""
        self._session: Store[dict[str, Any]] = Store(
            hass, SESSION_STORE_VERSION, session_store_key(unique_id), private=True
        )
        self._session_removed = False
        """Home Assistant 2026.10 may still return data that was just removed."""
        self._archive: Store[dict[str, Any]] = Store(
            hass, ARCHIVE_STORE_VERSION, archive_store_key(unique_id), private=True
        )
        self._history: Store[dict[str, Any]] = Store(
            hass, HISTORY_STORE_VERSION, history_store_key(unique_id)
        )

    async def async_load_state(self, contract_key: str) -> dict[str, Any]:
        """Return what is remembered about the imported history of a contract."""
        state = (await self._history.async_load() or {}).get(contract_key)
        return dict(state) if isinstance(state, dict) else {}

    async def async_update_state(self, contract_key: str, **changes: Any) -> None:  # noqa: ANN401
        """Remember more about the imported history of a contract."""
        state = {**(await self.async_load_state(contract_key)), **changes}
        await self._history.async_save(
            {**(await self._history.async_load() or {}), contract_key: state}
        )

    async def async_load_fill(self, contract_key: str) -> tuple[int, datetime | None]:
        """Return the checks in a row without new hours, and when the last one was."""
        state = await self.async_load_state(contract_key)
        if "attempts" not in state:
            return 0, None
        return int(state["attempts"]), dt_util.parse_datetime(state["at"])

    async def async_save_fill(self, contract_key: str, attempts: int, at: datetime) -> None:
        """Remember the last time that the missing hours were asked for."""
        await self.async_update_state(contract_key, attempts=attempts, at=at.isoformat())

    async def async_save(self, snapshot: WebSnapshot, session: SessionState) -> None:
        """Keep a snapshot and the session that will import the history."""
        archive = (await self.async_load_archive()).updated_with(snapshot.archive)
        await self._archive.async_save(archive.to_dict())
        await self._session.async_save(session.to_dict())
        self._session_removed = False

    async def async_load_archive(self) -> BillingArchive:
        """Return the billing archive (empty without a website synchronization)."""
        data = await self._archive.async_load()
        return BillingArchive.from_dict(data) if data else BillingArchive()

    async def async_load_session(self) -> SessionState | None:
        """Return the website session waiting to be used, if any."""
        if self._session_removed or not (data := await self._session.async_load()):
            return None
        try:
            return SessionState.from_dict(data)
        except TypeError, ValueError:
            _LOGGER.debug("Ignoring an invalid stored website session")
            return None

    async def async_remove_session(self) -> None:
        """Forget the website session."""
        self._session_removed = True
        await self._session.async_remove()

    async def async_remove(self) -> None:
        """Delete everything stored."""
        await self._session.async_remove()
        await self._archive.async_remove()
        await self._history.async_remove()
