"""Latency sensor of an SSH host."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SshHostConfigEntry
from .entity import SshHostEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SshHostConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the latency sensor."""
    coordinator = entry.runtime_data.coordinator
    entities: list[SensorEntity] = [SshHostForwards(coordinator)]
    # Only the active health check measures a latency.
    if coordinator.active:
        entities.append(SshHostLatency(coordinator))
    async_add_entities(entities)


class SshHostLatency(SshHostEntity, SensorEntity):
    """Round trip time of the health check command."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "command_latency")

    @property
    def available(self) -> bool:
        return self.coordinator.data.latency_ms is not None

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.latency_ms


class SshHostForwards(SshHostEntity, SensorEntity):
    """Number of active port forwards; the attribute lists them all."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "forwards")

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> int:
        return sum(1 for f in self.coordinator.host.forwards if f.is_active)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"forwards": [f.as_dict() for f in self.coordinator.host.forwards]}
