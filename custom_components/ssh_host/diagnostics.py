"""Diagnostics for SSH Host."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant

from . import SshHostConfigEntry
from .const import CONF_PASSPHRASE, CONF_PRIVATE_KEY

TO_REDACT = {CONF_PASSWORD, CONF_PASSPHRASE, CONF_PRIVATE_KEY}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SshHostConfigEntry
) -> dict[str, Any]:
    """Return diagnostics without secrets."""
    host = entry.runtime_data
    coordinator = host.coordinator
    return {
        "data": async_redact_data(dict(entry.data), TO_REDACT),
        "connected": host.is_connected,
        "last_update_success": coordinator.last_update_success,
        "last_error": coordinator.last_error,
        "latency_ms": coordinator.data.latency_ms if coordinator.data else None,
    }
