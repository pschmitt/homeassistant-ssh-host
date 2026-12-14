"""Base entity of the SSH Host integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SshHostCoordinator


class SshHostEntity(CoordinatorEntity[SshHostCoordinator]):
    """Entity attached to the SSH host device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: SshHostCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        host = coordinator.host
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=host.name,
            manufacturer="SSH",
            model="SSH host",
            model_id=host.label,
        )
