"""Sensors for the AguasGo integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import CURRENCY_EURO, PERCENTAGE, EntityCategory, UnitOfVolume

from aguasgo.const import LOCAL_TZ

from .const import HISTORY_STATES, PERIOD_DAYS
from .entity import AguasGoEntity, usage_attributes

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from aguasgo import CurrentPeriod, Invoice

    from .coordinator import AguasGoConfigEntry, AguasGoCoordinator, ContractData
    from .usage import Day

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class AguasGoSensorEntityDescription(SensorEntityDescription):
    """Describes an AguasGo sensor."""

    value_fn: Callable[[AguasGoCoordinator, ContractData], float | str | datetime | date | None]
    attributes_fn: Callable[[AguasGoCoordinator], dict[str, Any]] | None = None


def _meter_index(coordinator: AguasGoCoordinator, data: ContractData) -> float | None:  # noqa: ARG001
    """Meter index at the end of the latest published hour (m³).

    The app API does not report it: it is the index read once from the website
    plus the consumption imported since then.
    """
    return coordinator.meter_index


def _last_reading(coordinator: AguasGoCoordinator, data: ContractData) -> datetime | None:  # noqa: ARG001
    """End of the latest published hour."""
    return data.latest.start + timedelta(hours=1) if data.latest else None


def _period(coordinator: AguasGoCoordinator) -> CurrentPeriod | None:
    return coordinator.billing.period if coordinator.billing else None


def _period_attributes(coordinator: AguasGoCoordinator) -> dict[str, Any]:
    period = _period(coordinator)
    return {
        "since": period.start if period else None,
        "until": period.end if period else None,
        "estimated": period.estimated if period else None,
    }


def _last_invoice(coordinator: AguasGoCoordinator) -> Invoice | None:
    billing = coordinator.billing
    return billing.invoices[-1] if billing and billing.invoices else None


def _invoice_attributes(coordinator: AguasGoCoordinator) -> dict[str, Any]:
    invoice = _last_invoice(coordinator)
    return {
        "issued_on": invoice.issued_on if invoice else None,
        "concept": invoice.concept if invoice else None,
        "status": invoice.status if invoice else None,
    }


def _last_day(coordinator: AguasGoCoordinator) -> Day | None:
    return coordinator.usage.last_day if coordinator.usage else None


def _last_day_attributes(coordinator: AguasGoCoordinator) -> dict[str, Any]:
    day = _last_day(coordinator)
    return {
        "date": day.start.astimezone(LOCAL_TZ).date() if day else None,
        "quietest_hour": day.quietest if day else None,
    }


def _month_attributes(coordinator: AguasGoCoordinator) -> dict[str, Any]:
    return {"since": coordinator.usage.months.start if coordinator.usage else None}


def _previous_month_attributes(coordinator: AguasGoCoordinator) -> dict[str, Any]:
    return {"since": coordinator.usage.months.previous_start if coordinator.usage else None}


def _previous_month(coordinator: AguasGoCoordinator) -> float | None:
    previous = coordinator.usage.months.previous if coordinator.usage else None
    return None if previous is None else previous / 1000


def _daily_average(coordinator: AguasGoCoordinator) -> float | None:
    """Average of the last 30 days, which end at midnight."""
    month = coordinator.usage.comparisons["month"] if coordinator.usage else None
    return round(month.consumption / PERIOD_DAYS["month"], 1) if month else None


def _history_attributes(coordinator: AguasGoCoordinator) -> dict[str, Any]:
    return {
        "since": coordinator.history_since,
        "next_attempt": coordinator.next_import,
        "last_error": coordinator.import_error,
    }


SENSORS: tuple[AguasGoSensorEntityDescription, ...] = (
    AguasGoSensorEntityDescription(
        key="meter_reading",
        translation_key="meter_reading",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=3,
        value_fn=_meter_index,
    ),
    AguasGoSensorEntityDescription(
        key="last_reading",
        translation_key="last_reading",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_last_reading,
    ),
    AguasGoSensorEntityDescription(
        key="last_day",
        translation_key="last_day",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=0,
        value_fn=lambda c, _: day.consumption if (day := _last_day(c)) else None,
        attributes_fn=_last_day_attributes,
    ),
    AguasGoSensorEntityDescription(
        key="last_day_minimum",
        translation_key="last_day_minimum",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=0,
        value_fn=lambda c, _: day.minimum if (day := _last_day(c)) else None,
        attributes_fn=_last_day_attributes,
    ),
    AguasGoSensorEntityDescription(
        key="month_consumption",
        translation_key="month_consumption",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=2,
        value_fn=lambda c, _: c.usage.months.consumption / 1000 if c.usage else None,
        attributes_fn=_month_attributes,
    ),
    AguasGoSensorEntityDescription(
        key="previous_month_consumption",
        translation_key="previous_month_consumption",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=2,
        value_fn=lambda c, _: _previous_month(c),
        attributes_fn=_previous_month_attributes,
    ),
    AguasGoSensorEntityDescription(
        key="daily_average",
        translation_key="daily_average",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=0,
        value_fn=lambda c, _: _daily_average(c),
    ),
    AguasGoSensorEntityDescription(
        key="history",
        translation_key="history",
        device_class=SensorDeviceClass.ENUM,
        options=list(HISTORY_STATES),
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c, _: c.history_status,
        attributes_fn=_history_attributes,
    ),
    AguasGoSensorEntityDescription(
        key="unbilled_consumption",
        translation_key="unbilled_consumption",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=0,
        value_fn=lambda c, _: period.consumption_m3 if (period := _period(c)) else None,
        attributes_fn=_period_attributes,
    ),
    AguasGoSensorEntityDescription(
        key="unbilled_cost",
        translation_key="unbilled_cost",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        suggested_display_precision=2,
        value_fn=lambda c, _: period.cost_eur if (period := _period(c)) else None,
        attributes_fn=_period_attributes,
    ),
    AguasGoSensorEntityDescription(
        key="next_invoice",
        translation_key="next_invoice",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda c, _: period.next_invoice_on if (period := _period(c)) else None,
    ),
    AguasGoSensorEntityDescription(
        key="last_invoice",
        translation_key="last_invoice",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        suggested_display_precision=2,
        value_fn=lambda c, _: invoice.amount_eur if (invoice := _last_invoice(c)) else None,
        attributes_fn=_invoice_attributes,
    ),
)

USAGE_SENSORS = {
    period: SensorEntityDescription(
        key=f"usage_{period}",
        translation_key=f"usage_{period}",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    )
    for period in PERIOD_DAYS
}


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: AguasGoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        AguasGoSensor(coordinator, reference, description)
        for reference in coordinator.data.contracts
        for description in SENSORS
    )
    async_add_entities(
        AguasGoUsageSensor(coordinator, reference, description, period)
        for reference in coordinator.data.contracts
        for period, description in USAGE_SENSORS.items()
    )


class AguasGoSensor(AguasGoEntity, SensorEntity):
    """A sensor of one contract."""

    entity_description: AguasGoSensorEntityDescription

    @property
    def native_value(self) -> float | str | datetime | date | None:
        """Return the sensor value."""
        data = self.contract_data
        if data is None:
            return None
        return self.entity_description.value_fn(self.coordinator, data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the details of the value."""
        attributes_fn = self.entity_description.attributes_fn
        return attributes_fn(self.coordinator) if attributes_fn else None


class AguasGoUsageSensor(AguasGoEntity, SensorEntity):
    """How much a period differs from the usual consumption."""

    def __init__(
        self,
        coordinator: AguasGoCoordinator,
        reference: str,
        description: SensorEntityDescription,
        period: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, reference, description)
        self._period = period

    @property
    def native_value(self) -> float | None:
        """Return the difference (%)."""
        usage = self.coordinator.usage
        comparison = usage.comparisons[self._period] if usage else None
        percent = comparison.percent if comparison else None
        return None if percent is None else round(percent, 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the figures compared."""
        return usage_attributes(self.coordinator.usage, self._period)
