"""Periodic health check of an SSH host."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import SshHostError
from .const import DEFAULT_SCAN_INTERVAL, DOMAIN, HEALTH_COMMAND

if TYPE_CHECKING:
    from .client import SshHost

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True, frozen=True)
class SshHostHealth:
    """Result of one health check."""

    latency_ms: float


class SshHostCoordinator(DataUpdateCoordinator[SshHostHealth]):
    """Run a trivial command to see whether the host answers."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, host: SshHost) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {host.label}",
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.host = host
        self.last_error: str | None = None

    async def _async_update_data(self) -> SshHostHealth:
        try:
            result = await self.host.async_run(HEALTH_COMMAND, timeout=15)
        except SshHostError as err:
            self.last_error = str(err)
            raise UpdateFailed(str(err)) from err
        self.last_error = None
        return SshHostHealth(latency_ms=round(result.duration * 1000, 1))
