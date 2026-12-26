"""Sensors for the AguasGo integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfVolume

from .const import PERIOD_DAYS
from .entity import AguasGoEntity, usage_attributes

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import AguasGoConfigEntry, AguasGoCoordinator, ContractData

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class AguasGoSensorEntityDescription(SensorEntityDescription):
    """Describes an AguasGo sensor."""

    value_fn: Callable[[AguasGoCoordinator, ContractData], float | datetime | None]


def _meter_index(coordinator: AguasGoCoordinator, data: ContractData) -> float | None:  # noqa: ARG001
    """Meter index at the end of the latest published hour (m³).

    The app API does not report it: it is the index read once from the website
    plus the consumption imported since then.
    """
    return coordinator.meter_index


def _last_reading(coordinator: AguasGoCoordinator, data: ContractData) -> datetime | None:  # noqa: ARG001
    """End of the latest published hour."""
    return data.latest.start + timedelta(hours=1) if data.latest else None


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
    def native_value(self) -> float | datetime | None:
        """Return the sensor value."""
        data = self.contract_data
        if data is None:
            return None
        return self.entity_description.value_fn(self.coordinator, data)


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
