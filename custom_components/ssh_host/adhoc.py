"""Ad-hoc SSH targets: run a command on a host that is not an SSH Host device.

The host key is pinned on first use (like OpenSSH's ``accept-new``) in
``.storage/ssh_host.known_hosts``; a changed key is refused until it is
forgotten with ``ssh_host.forget_host_key``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .client import (
    SshCommandResult,
    SshHost,
    SshHostConfig,
    SshHostKeyMismatchError,
    async_fetch_host_key,
    fingerprint,
)
from .const import DEFAULT_KEY_PATH, DEFAULT_PORT, DEFAULT_USERNAME, DOMAIN

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = f"{DOMAIN}.known_hosts"
STORAGE_VERSION = 1
DATA_ADHOC = f"{DOMAIN}_adhoc"
_TARGET_KEYS = ("host", "username", "port", "key_path", "fallback_hosts")


def target_key(host: str, port: int) -> str:
    """Return the key a pinned host key is stored under."""
    return f"{host.lower()}:{port}"


class AdHocHosts:
    """Pinned host keys of ad-hoc targets."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, str]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._keys: dict[str, str] | None = None
        self._lock = asyncio.Lock()

    async def _async_keys(self) -> dict[str, str]:
        if self._keys is None:
            self._keys = await self._store.async_load() or {}
        return self._keys

    async def async_pinned(self, host: str, port: int) -> str | None:
        """Return the pinned known_hosts line of a target."""
        return (await self._async_keys()).get(target_key(host, port))

    async def async_pin(self, host: str, port: int, line: str) -> None:
        """Pin a target's host key."""
        keys = await self._async_keys()
        keys[target_key(host, port)] = line
        self._store.async_delay_save(lambda: dict(keys), 1)

    async def async_forget(self, host: str, port: int) -> bool:
        """Forget a target's host key; return whether one was pinned."""
        keys = await self._async_keys()
        if keys.pop(target_key(host, port), None) is None:
            return False
        self._store.async_delay_save(lambda: dict(keys), 1)
        return True

    @asynccontextmanager
    async def async_open(
        self,
        *,
        host: str,
        username: str = DEFAULT_USERNAME,
        port: int = DEFAULT_PORT,
        key_path: str = DEFAULT_KEY_PATH,
        fallback_hosts: list[str] | None = None,
    ) -> AsyncIterator[SshHost]:
        """Yield a one-off SshHost for the target, closed afterwards."""
        fallbacks = fallback_hosts or []
        async with self._lock:
            line = await self.async_pinned(host, port)
            if line is None:
                line = await async_fetch_host_key(host, port, fallbacks=fallbacks)
                await self.async_pin(host, port, line)
                _LOGGER.info("Pinned the host key of %s:%s: %s", host, port, fingerprint(line))
        config = SshHostConfig(
            name=f"{username}@{host}",
            host=host,
            port=port,
            username=username,
            key_path=key_path,
            known_hosts=line,
            fallback_hosts=fallbacks,
            keepalive=0,
        )
        ssh_host = SshHost(self.hass, config)
        try:
            yield ssh_host
        except SshHostKeyMismatchError as err:
            raise SshHostKeyMismatchError(
                f"{err}. If it changed on purpose, call ssh_host.forget_host_key "
                f"for {host} (port {port}) and try again."
            ) from err
        finally:
            await ssh_host.async_close()

    async def async_run(self, *, command: str, **kwargs: Any) -> SshCommandResult:
        """Run ``command`` on a one-off connection to the target."""
        target = {k: kwargs.pop(k) for k in list(kwargs) if k in _TARGET_KEYS}
        async with self.async_open(**target) as ssh_host:
            return await ssh_host.async_run(command, **kwargs)


def get_adhoc(hass: HomeAssistant) -> AdHocHosts:
    """Return the shared ad-hoc target registry."""
    if DATA_ADHOC not in hass.data:
        hass.data[DATA_ADHOC] = AdHocHosts(hass)
    return hass.data[DATA_ADHOC]


def find_ssh_host(
    hass: HomeAssistant, host: str, username: str, port: int, key_path: str | None
) -> SshHost | None:
    """Return the loaded SSH Host device for user@host:port, if any.

    A different key file than the device's means another login (for example
    a key with a forced command), so it does not match.
    """
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        cfg: SshHostConfig = entry.runtime_data.config
        if (
            cfg.username == username
            and port == cfg.port
            and host.lower() in (h.lower() for h in cfg.hosts)
            and (key_path is None or key_path == cfg.key_path)
        ):
            return entry.runtime_data
    return None
