"""Sensors for the AguasGo integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory, UnitOfVolume

from .entity import AguasGoEntity

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from aguasgo import HourlyReading

    from .coordinator import AguasGoConfigEntry

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class AguasGoSensorEntityDescription(SensorEntityDescription):
    """Describes an AguasGo sensor."""

    value_fn: Callable[[HourlyReading], float | datetime]


def _meter_index(reading: HourlyReading) -> float:
    """Meter index at the end of the latest published hour (m³)."""
    return round(reading.meter_reading_m3 + reading.consumption_liters / 1000, 4)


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
        value_fn=lambda reading: reading.start + timedelta(hours=1),
    ),
)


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


class AguasGoSensor(AguasGoEntity, SensorEntity):
    """A sensor of one contract."""

    entity_description: AguasGoSensorEntityDescription

    @property
    def native_value(self) -> float | datetime | None:
        """Return the sensor value."""
        data = self.contract_data
        if data is None or data.latest is None:
            return None
        return self.entity_description.value_fn(data.latest)
