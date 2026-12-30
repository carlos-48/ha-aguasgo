"""Buttons for the AguasGo integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .entity import AguasGoEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import AguasGoConfigEntry

PARALLEL_UPDATES = 1

SYNC = ButtonEntityDescription(
    key="sync", translation_key="sync", entity_category=EntityCategory.DIAGNOSTIC
)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: AguasGoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons."""
    coordinator = entry.runtime_data
    async_add_entities(
        AguasGoSyncButton(coordinator, reference, SYNC) for reference in coordinator.data.contracts
    )


class AguasGoSyncButton(AguasGoEntity, ButtonEntity):
    """Ask the company for new data now."""

    @property
    def available(self) -> bool:
        """Stay available after a failure, to try again."""
        return self.contract_data is not None

    async def async_press(self) -> None:
        """Refresh the data and tell the user if it fails."""
        await self.coordinator.async_refresh()
        if not self.coordinator.last_update_success:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="sync_failed",
                translation_placeholders={"error": str(self.coordinator.last_exception)},
            ) from self.coordinator.last_exception
