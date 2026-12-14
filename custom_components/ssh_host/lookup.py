"""Resolve SSH hosts by config entry id or device id."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr

from .client import SshHost, SshHostNotFoundError
from .const import DOMAIN


@callback
def async_get_ssh_host(hass: HomeAssistant, reference: str) -> SshHost:
    """Return the SSH host for a config entry id or device id.

    Raises SshHostNotFoundError when no loaded ssh_host entry matches.
    """
    entry = hass.config_entries.async_get_entry(reference)
    if entry is None:
        device = dr.async_get(hass).async_get(reference)
        if device is not None:
            entry = next(
                (
                    e
                    for e_id in device.config_entries
                    if (e := hass.config_entries.async_get_entry(e_id)) and e.domain == DOMAIN
                ),
                None,
            )
    if entry is None or entry.domain != DOMAIN:
        raise SshHostNotFoundError(f"No SSH host {reference!r}")
    if entry.state is not ConfigEntryState.LOADED:
        raise SshHostNotFoundError(f"SSH host {entry.title!r} is not loaded")
    return entry.runtime_data
