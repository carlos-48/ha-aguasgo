"""Base entity for the AguasGo integration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AguasGoCoordinator, ContractData

if TYPE_CHECKING:
    from homeassistant.helpers.entity import EntityDescription

    from .usage import Usage


def usage_attributes(usage: Usage | None, period: str) -> dict[str, Any]:
    """Return the litres of a period, the usual ones and when the period ends."""
    comparison = usage.comparisons[period] if usage else None
    usual = comparison.usual if comparison else None
    return {
        "consumption": round(comparison.consumption) if comparison else None,
        "usual": round(usual) if usual is not None else None,
        "until": comparison.end if comparison else None,
    }


class AguasGoEntity(CoordinatorEntity[AguasGoCoordinator]):
    """An entity bound to one water supply contract."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: AguasGoCoordinator,
        reference: str,
        description: EntityDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self._reference = reference
        device_id = f"{coordinator.site_id}_{reference}"
        self._attr_unique_id = f"{device_id}_{description.key}"
        data = coordinator.data.contracts.get(reference)
        shown = data.contract.reference if data is not None else reference
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=f"{coordinator.site.name} {shown}",
            manufacturer=coordinator.site.name,
            model="Water supply contract",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=f"{coordinator.site.url}/VirtualOffice/Secure",
        )

    @property
    def contract_data(self) -> ContractData | None:
        """Return the data of this entity's contract."""
        return self.coordinator.data.contracts.get(self._reference)

    @property
    def available(self) -> bool:
        """Return whether there is data worth showing.

        The company publishes once a day, so a failed check does not make the last
        data wrong: it is kept for some time.
        """
        return (
            super().available or self.coordinator.has_recent_data
        ) and self.contract_data is not None
