"""Actions of the SSH Host integration."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import voluptuous as vol
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .adhoc import find_ssh_host, get_adhoc
from .client import SshHost, SshHostNotFoundError, SshHostTimeoutError
from .const import (
    ATTR_CHECK,
    ATTR_COMMAND,
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DEVICE_ID,
    ATTR_FALLBACK_HOSTS,
    ATTR_HOST,
    ATTR_KEY_PATH,
    ATTR_LOCAL_PATH,
    ATTR_PORT,
    ATTR_PRESERVE,
    ATTR_RECURSIVE,
    ATTR_REMOTE_PATH,
    ATTR_STDIN,
    ATTR_TIMEOUT,
    ATTR_TTY,
    ATTR_USERNAME,
    DEFAULT_COMMAND_TIMEOUT,
    DEFAULT_KEY_PATH,
    DEFAULT_PORT,
    DEFAULT_TRANSFER_TIMEOUT,
    DEFAULT_USERNAME,
    DOMAIN,
    SERVICE_DOWNLOAD,
    SERVICE_EXECUTE,
    SERVICE_FORGET_HOST_KEY,
    SERVICE_UPLOAD,
)
from .lookup import async_get_ssh_host

TARGET = "target"

TARGET_FIELDS = {
    vol.Exclusive(ATTR_DEVICE_ID, TARGET): cv.string,
    vol.Exclusive(ATTR_CONFIG_ENTRY_ID, TARGET): cv.string,
    # Ad-hoc target: an SSH Host device for user@host:port when there is
    # one, a one-off connection with a host key pinned on first use otherwise.
    vol.Exclusive(ATTR_HOST, TARGET): cv.string,
    vol.Optional(ATTR_USERNAME): cv.string,
    vol.Optional(ATTR_PORT, default=DEFAULT_PORT): cv.port,
    vol.Optional(ATTR_KEY_PATH): cv.string,
    vol.Optional(ATTR_FALLBACK_HOSTS): vol.All(cv.ensure_list, [cv.string]),
}
HAS_TARGET = cv.has_at_least_one_key(ATTR_DEVICE_ID, ATTR_CONFIG_ENTRY_ID, ATTR_HOST)

EXECUTE_SCHEMA = vol.All(
    vol.Schema(
        {
            **TARGET_FIELDS,
            vol.Required(ATTR_COMMAND): cv.string,
            vol.Optional(ATTR_STDIN): cv.string,
            vol.Optional(ATTR_TIMEOUT, default=DEFAULT_COMMAND_TIMEOUT): vol.All(
                vol.Coerce(float), vol.Range(min=1, max=3600)
            ),
            vol.Optional(ATTR_CHECK, default=False): cv.boolean,
            vol.Optional(ATTR_TTY, default=False): cv.boolean,
        }
    ),
    HAS_TARGET,
)

TRANSFER_SCHEMA = vol.All(
    vol.Schema(
        {
            **TARGET_FIELDS,
            vol.Required(ATTR_LOCAL_PATH): cv.string,
            vol.Required(ATTR_REMOTE_PATH): cv.string,
            vol.Optional(ATTR_RECURSIVE, default=False): cv.boolean,
            vol.Optional(ATTR_PRESERVE, default=False): cv.boolean,
            vol.Optional(ATTR_TIMEOUT, default=DEFAULT_TRANSFER_TIMEOUT): vol.All(
                vol.Coerce(float), vol.Range(min=1, max=86400)
            ),
        }
    ),
    HAS_TARGET,
)

FORGET_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_HOST): cv.string,
        vol.Optional(ATTR_PORT, default=DEFAULT_PORT): cv.port,
    }
)


def _split_user(data: dict) -> tuple[str, str]:
    """Return (username, host); ``host`` may be given as user@host."""
    host = data[ATTR_HOST].strip()
    username = data.get(ATTR_USERNAME)
    if "@" in host:
        user_part, host = host.rsplit("@", 1)
        username = username or user_part
    return (username or DEFAULT_USERNAME).strip(), host


@asynccontextmanager
async def _async_target(hass: HomeAssistant, data: dict) -> AsyncIterator[SshHost]:
    """Yield the SshHost a call targets: a device, or user@host."""
    if ATTR_HOST not in data:
        reference = data.get(ATTR_DEVICE_ID) or data[ATTR_CONFIG_ENTRY_ID]
        try:
            host = async_get_ssh_host(hass, reference)
        except SshHostNotFoundError as err:
            raise ServiceValidationError(str(err)) from err
        yield host
        return
    username, address = _split_user(data)
    port = data[ATTR_PORT]
    key_path = data.get(ATTR_KEY_PATH)
    device = find_ssh_host(hass, address, username, port, key_path)
    if device is not None:
        yield device
        return
    async with get_adhoc(hass).async_open(
        host=address,
        username=username,
        port=port,
        key_path=key_path or DEFAULT_KEY_PATH,
        fallback_hosts=data.get(ATTR_FALLBACK_HOSTS),
    ) as host:
        yield host


async def _async_allowed_local_path(hass: HomeAssistant, path: str) -> Path:
    """Return ``path`` if Home Assistant may access it (allowlist_external_dirs)."""
    local = Path(path)
    if not local.is_absolute():
        raise ServiceValidationError(f"{path}: the local path must be absolute")
    if not await hass.async_add_executor_job(hass.config.is_allowed_path, str(local)):
        raise ServiceValidationError(
            f"{path} is not in allowlist_external_dirs of the Home Assistant configuration"
        )
    return local


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the integration."""

    async def _execute(call: ServiceCall) -> ServiceResponse:
        async with _async_target(hass, call.data) as host:
            result = await host.async_run(
                call.data[ATTR_COMMAND],
                stdin=call.data.get(ATTR_STDIN),
                timeout=call.data[ATTR_TIMEOUT],
                check=call.data[ATTR_CHECK],
                tty=call.data[ATTR_TTY],
            )
        return result.as_dict()

    async def _transfer(call: ServiceCall) -> ServiceResponse:
        local = await _async_allowed_local_path(hass, call.data[ATTR_LOCAL_PATH])
        remote = call.data[ATTR_REMOTE_PATH]
        options = {
            "recurse": call.data[ATTR_RECURSIVE],
            "preserve": call.data[ATTR_PRESERVE],
        }
        upload = call.service == SERVICE_UPLOAD
        if upload and not await hass.async_add_executor_job(local.exists):
            raise ServiceValidationError(f"{local} does not exist")
        if not upload and not await hass.async_add_executor_job(local.parent.is_dir):
            raise ServiceValidationError(f"{local.parent} is not a directory")
        started = time.monotonic()
        async with _async_target(hass, call.data) as host:
            try:
                async with asyncio.timeout(call.data[ATTR_TIMEOUT]):
                    if upload:
                        await host.async_upload(local, remote, **options)
                    else:
                        await host.async_download(remote, local, **options)
            except TimeoutError as err:
                raise SshHostTimeoutError(
                    f"{host.label}: copy timed out after {call.data[ATTR_TIMEOUT]}s"
                ) from err
        return {
            "source": str(local) if upload else f"{host.label}:{remote}",
            "destination": f"{host.label}:{remote}" if upload else str(local),
            "duration": round(time.monotonic() - started, 3),
        }

    async def _forget(call: ServiceCall) -> ServiceResponse:
        host = call.data[ATTR_HOST].strip().rsplit("@", 1)[-1]
        forgotten = await get_adhoc(hass).async_forget(host, call.data[ATTR_PORT])
        return {"forgotten": forgotten}

    hass.services.async_register(
        DOMAIN,
        SERVICE_EXECUTE,
        _execute,
        schema=EXECUTE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    for service in (SERVICE_UPLOAD, SERVICE_DOWNLOAD):
        hass.services.async_register(
            DOMAIN,
            service,
            _transfer,
            schema=TRANSFER_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
    hass.services.async_register(
        DOMAIN,
        SERVICE_FORGET_HOST_KEY,
        _forget,
        schema=FORGET_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
