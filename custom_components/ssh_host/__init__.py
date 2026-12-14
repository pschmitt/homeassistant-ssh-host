"""SSH Host: reusable SSH connections for Home Assistant.

Other integrations target an SSH host device instead of carrying their own
host name, user and key. See ``client.py`` for the API they use.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .client import (
    SshCommandError,
    SshCommandResult,
    SshHost,
    SshHostAuthError,
    SshHostConfig,
    SshHostConnectionError,
    SshHostError,
    SshHostKeyError,
    SshHostKeyMismatchError,
    SshHostNotFoundError,
    SshHostTimeoutError,
)
from .const import DOMAIN
from .coordinator import SshHostCoordinator, async_delete_issues
from .lookup import async_get_ssh_host
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type SshHostConfigEntry = ConfigEntry[SshHost]

__all__ = [
    "SshCommandError",
    "SshCommandResult",
    "SshHost",
    "SshHostAuthError",
    "SshHostConnectionError",
    "SshHostError",
    "SshHostKeyError",
    "SshHostKeyMismatchError",
    "SshHostNotFoundError",
    "SshHostTimeoutError",
    "async_get_ssh_host",
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration-wide actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SshHostConfigEntry) -> bool:
    """Set up one SSH host. Connecting happens in the background."""
    config = SshHostConfig.from_mapping({**entry.data, **entry.options})
    host = SshHost(
        hass,
        config,
        jump_resolver=lambda ref: async_get_ssh_host(hass, ref),
        entry_id=entry.entry_id,
    )
    host.coordinator = SshHostCoordinator(hass, entry, host)
    entry.runtime_data = host

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    entry.async_on_unload(host.coordinator.async_start())
    if host.coordinator.active:
        entry.async_create_background_task(
            hass, host.coordinator.async_refresh(), f"{DOMAIN} first check {config.label}"
        )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SshHostConfigEntry) -> bool:
    """Unload an SSH host and close its connection."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_close()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: SshHostConfigEntry) -> None:
    """Remove the host's repairs."""
    async_delete_issues(hass, entry.entry_id)


async def _async_update_listener(hass: HomeAssistant, entry: SshHostConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
