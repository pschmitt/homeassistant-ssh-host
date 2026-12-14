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
        """Unknown until the first operation; then on or off, never unavailable."""
        return self.coordinator.data.reachable is not None

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data.reachable)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        return {
            "target": self.coordinator.host.label,
            "connected_host": self.coordinator.host.connected_host,
            "health_check": "active" if self.coordinator.active else "passive",
            "healthy": data.healthy,
            "last_contact": data.last_contact,
            "failing_since": data.failing_since,
            "last_error": data.last_error,
        }
