"""Connectivity binary sensor of an SSH host."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SshHostConfigEntry
from .entity import SshHostEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SshHostConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the connectivity sensor."""
    async_add_entities([SshHostConnectivity(entry.runtime_data.coordinator)])


class SshHostConnectivity(SshHostEntity, BinarySensorEntity):
    """On while the host answers SSH commands."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "reachable")

    @property
    def available(self) -> bool:
        """Report off rather than unavailable when the host is down."""
        return self.coordinator.data is not None or self.coordinator.last_error is not None

    @property
    def is_on(self) -> bool:
        return self.coordinator.last_update_success and self.coordinator.data is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"target": self.coordinator.host.label, "last_error": self.coordinator.last_error}
