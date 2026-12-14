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

from .client import SshHostNotFoundError
from .const import (
    ATTR_CHECK,
    ATTR_COMMAND,
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DEVICE_ID,
    ATTR_STDIN,
    ATTR_TIMEOUT,
    DEFAULT_COMMAND_TIMEOUT,
    DOMAIN,
    SERVICE_EXECUTE,
)
from .lookup import async_get_ssh_host

EXECUTE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Exclusive(ATTR_DEVICE_ID, "target"): cv.string,
            vol.Exclusive(ATTR_CONFIG_ENTRY_ID, "target"): cv.string,
            vol.Required(ATTR_COMMAND): cv.string,
            vol.Optional(ATTR_STDIN): cv.string,
            vol.Optional(ATTR_TIMEOUT, default=DEFAULT_COMMAND_TIMEOUT): vol.All(
                vol.Coerce(float), vol.Range(min=1, max=3600)
            ),
            vol.Optional(ATTR_CHECK, default=False): cv.boolean,
        }
    ),
    cv.has_at_least_one_key(ATTR_DEVICE_ID, ATTR_CONFIG_ENTRY_ID),
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register ``ssh_host.execute``."""

    async def _execute(call: ServiceCall) -> ServiceResponse:
        reference = call.data.get(ATTR_DEVICE_ID) or call.data[ATTR_CONFIG_ENTRY_ID]
        try:
            host = async_get_ssh_host(hass, reference)
        except SshHostNotFoundError as err:
            raise ServiceValidationError(str(err)) from err
        result = await host.async_run(
            call.data[ATTR_COMMAND],
            stdin=call.data.get(ATTR_STDIN),
            timeout=call.data[ATTR_TIMEOUT],
            check=call.data[ATTR_CHECK],
        )
        return result.as_dict()

    hass.services.async_register(
        DOMAIN,
        SERVICE_EXECUTE,
        _execute,
        schema=EXECUTE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
