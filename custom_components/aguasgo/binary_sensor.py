"""Binary sensors for the AguasGo integration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass

from .entity import AguasGoEntity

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


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: AguasGoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        AguasGoNightConsumptionSensor(coordinator, reference, NIGHT_CONSUMPTION)
        for reference in coordinator.data.contracts
    )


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
