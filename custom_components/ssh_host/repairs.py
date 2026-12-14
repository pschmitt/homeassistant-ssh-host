"""Repair flows of SSH Host: pin a host key that changed on purpose."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .client import SshHostError, async_fetch_host_key, fingerprint
from .const import CONF_JUMP_HOST, CONF_KNOWN_HOSTS, DOMAIN
from .lookup import async_get_ssh_host


class PinHostKeyFlow(RepairsFlow):
    """Replace the pinned host key with the one the host presents now."""

    def __init__(self, data: dict[str, Any], placeholders: dict[str, str]) -> None:
        self._entry_id: str = data["entry_id"]
        self._line: str = data["known_hosts"]
        self._placeholders = placeholders

    async def async_step_init(
        self, user_input: dict[str, str] | None = None
    ) -> data_entry_flow.FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> data_entry_flow.FlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_removed")
        placeholders = {
            "target": "",
            "since": "",
            "pinned": "",
            **self._placeholders,
            "name": entry.title,
            "fingerprint": fingerprint(self._line),
        }
        if user_input is None:
            return self.async_show_form(
                step_id="confirm", data_schema=vol.Schema({}), description_placeholders=placeholders
            )

        # Pin only the key that was shown, and only if the host still presents it.
        host = entry.runtime_data
        cfg = host.config
        try:
            tunnel = None
            if entry.data.get(CONF_JUMP_HOST):
                jump = async_get_ssh_host(self.hass, entry.data[CONF_JUMP_HOST])
                tunnel = await jump.async_get_connection()
            current = await async_fetch_host_key(
                cfg.host, cfg.port, tunnel=tunnel, fallbacks=cfg.fallback_hosts
            )
        except SshHostError:
            return self.async_abort(reason="cannot_connect", description_placeholders=placeholders)
        if current.split()[1:3] != self._line.split()[1:3]:
            return self.async_abort(
                reason="key_changed_again",
                description_placeholders={**placeholders, "current": fingerprint(current)},
            )
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_KNOWN_HOSTS: self._line}
        )
        # The update listener reloads the entry, which reconnects with the new key.
        return self.async_create_entry(data={})


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Return the fix flow of a repair."""
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    placeholders = dict(issue.translation_placeholders or {}) if issue else {}
    return PinHostKeyFlow(data or {}, placeholders)
