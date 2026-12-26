"""Binary sensors for the AguasGo integration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
)
from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.helpers import entity_registry as er

from .const import ALERTS, CONF_ENABLED, DOMAIN, RUN_ALERTS
from .entity import AguasGoEntity, usage_attributes
from .usage import is_high

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import AguasGoConfigEntry

PARALLEL_UPDATES = 0

NIGHT_CONSUMPTION = BinarySensorEntityDescription(
    key="night_consumption",
    translation_key="night_consumption",
    device_class=BinarySensorDeviceClass.PROBLEM,
)

ALERT_SENSORS = tuple(
    BinarySensorEntityDescription(
        key=alert, translation_key=alert, device_class=BinarySensorDeviceClass.PROBLEM
    )
    for alert in ALERTS
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AguasGoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = []
    registry = er.async_get(hass)
    for reference in coordinator.data.contracts:
        entities.append(AguasGoNightConsumptionSensor(coordinator, reference, NIGHT_CONSUMPTION))
        for description in ALERT_SENSORS:
            entity = (
                AguasGoRunSensor if description.key in RUN_ALERTS else AguasGoHighUsageSensor
            )(coordinator, reference, description)
            if coordinator.alerts[description.key][CONF_ENABLED]:
                entities.append(entity)
            elif entity_id := registry.async_get_entity_id(
                BINARY_SENSOR_DOMAIN, DOMAIN, entity.unique_id or ""
            ):
                registry.async_remove(entity_id)
    async_add_entities(entities)


class AguasGoNightConsumptionSensor(AguasGoEntity, BinarySensorEntity):
    """On when the site reports continuous night-time consumption (possible leak)."""

    @property
    def is_on(self) -> bool | None:
        """Return whether the site reports an alarm in the last days."""
        data = self.contract_data
        return None if data is None else bool(data.alarms)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the message published by the site."""
        data = self.contract_data
        return {"message": data.alarms[0] if data and data.alarms else None}


class AguasGoRunSensor(AguasGoEntity, BinarySensorEntity):
    """On when the water did not stop running for hours."""

    @property
    def is_on(self) -> bool | None:
        """Return whether there is such a run in the last 24 published hours."""
        usage = self.coordinator.usage
        return None if usage is None else usage.runs[self.entity_description.key] is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return when it started and how much water runs at least."""
        usage = self.coordinator.usage
        run = usage.runs[self.entity_description.key] if usage else None
        return {
            "since": run.since if run else None,
            "until": run.until if run else None,
            "hours": run.hours if run else None,
            "min_flow": run.min_flow if run else None,
        }


class AguasGoHighUsageSensor(AguasGoEntity, BinarySensorEntity):
    """On when a period exceeds the limits chosen by the user."""

    @property
    def is_on(self) -> bool | None:
        """Return whether the consumption is too high."""
        key = self.entity_description.key
        usage = self.coordinator.usage
        if usage is None or (comparison := usage.comparisons[key]) is None:
            return None
        return is_high(comparison, self.coordinator.alerts[key])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the figures compared."""
        return usage_attributes(self.coordinator.usage, self.entity_description.key)
