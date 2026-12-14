"""Actions of the SSH Host integration."""

from __future__ import annotations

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
from .client import SshHostNotFoundError
from .const import (
    ATTR_CHECK,
    ATTR_COMMAND,
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DEVICE_ID,
    ATTR_FALLBACK_HOSTS,
    ATTR_HOST,
    ATTR_KEY_PATH,
    ATTR_PORT,
    ATTR_STDIN,
    ATTR_TIMEOUT,
    ATTR_TTY,
    ATTR_USERNAME,
    DEFAULT_COMMAND_TIMEOUT,
    DEFAULT_KEY_PATH,
    DEFAULT_PORT,
    DEFAULT_USERNAME,
    DOMAIN,
    SERVICE_EXECUTE,
    SERVICE_FORGET_HOST_KEY,
)
from .lookup import async_get_ssh_host

TARGET = "target"

EXECUTE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Exclusive(ATTR_DEVICE_ID, TARGET): cv.string,
            vol.Exclusive(ATTR_CONFIG_ENTRY_ID, TARGET): cv.string,
            # Ad-hoc target: an SSH Host device for user@host:port when there is
            # one, a one-off connection with a host key pinned on first use otherwise.
            vol.Exclusive(ATTR_HOST, TARGET): cv.string,
            vol.Optional(ATTR_USERNAME): cv.string,
            vol.Optional(ATTR_PORT, default=DEFAULT_PORT): cv.port,
            vol.Optional(ATTR_KEY_PATH): cv.string,
            vol.Optional(ATTR_FALLBACK_HOSTS): vol.All(cv.ensure_list, [cv.string]),
            vol.Required(ATTR_COMMAND): cv.string,
            vol.Optional(ATTR_STDIN): cv.string,
            vol.Optional(ATTR_TIMEOUT, default=DEFAULT_COMMAND_TIMEOUT): vol.All(
                vol.Coerce(float), vol.Range(min=1, max=3600)
            ),
            vol.Optional(ATTR_CHECK, default=False): cv.boolean,
            vol.Optional(ATTR_TTY, default=False): cv.boolean,
        }
    ),
    cv.has_at_least_one_key(ATTR_DEVICE_ID, ATTR_CONFIG_ENTRY_ID, ATTR_HOST),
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


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register ``ssh_host.execute`` and ``ssh_host.forget_host_key``."""

    async def _execute(call: ServiceCall) -> ServiceResponse:
        run_kwargs = {
            "stdin": call.data.get(ATTR_STDIN),
            "timeout": call.data[ATTR_TIMEOUT],
            "check": call.data[ATTR_CHECK],
            "tty": call.data[ATTR_TTY],
        }
        if ATTR_HOST in call.data:
            username, address = _split_user(call.data)
            port = call.data[ATTR_PORT]
            key_path = call.data.get(ATTR_KEY_PATH)
            device = find_ssh_host(hass, address, username, port, key_path)
            if device is not None:
                result = await device.async_run(call.data[ATTR_COMMAND], **run_kwargs)
            else:
                result = await get_adhoc(hass).async_run(
                    host=address,
                    username=username,
                    port=port,
                    key_path=key_path or DEFAULT_KEY_PATH,
                    fallback_hosts=call.data.get(ATTR_FALLBACK_HOSTS),
                    command=call.data[ATTR_COMMAND],
                    **run_kwargs,
                )
            return result.as_dict()

        reference = call.data.get(ATTR_DEVICE_ID) or call.data[ATTR_CONFIG_ENTRY_ID]
        try:
            host = async_get_ssh_host(hass, reference)
        except SshHostNotFoundError as err:
            raise ServiceValidationError(str(err)) from err
        result = await host.async_run(call.data[ATTR_COMMAND], **run_kwargs)
        return result.as_dict()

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
    hass.services.async_register(
        DOMAIN,
        SERVICE_FORGET_HOST_KEY,
        _forget,
        schema=FORGET_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
