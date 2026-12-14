"""Config flow for SSH Host."""

from __future__ import annotations

import logging
from typing import Any

import asyncssh
import voluptuous as vol
from homeassistant import data_entry_flow
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    ConfigEntrySelector,
    ConfigEntrySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .client import (
    SshHost,
    SshHostAuthError,
    SshHostConfig,
    SshHostError,
    SshHostKeyError,
    SshHostNotFoundError,
    SshHostTimeoutError,
    async_fetch_host_key,
    fingerprint,
    parse_hosts,
)
from .const import (
    CONF_EPHEMERAL,
    CONF_FALLBACK_HOSTS,
    CONF_HEALTH_CHECK_COMMAND,
    CONF_HEALTH_CHECK_INTERVAL,
    CONF_HEALTH_CHECK_MODE,
    CONF_JUMP_HOST,
    CONF_KEY_PATH,
    CONF_KNOWN_HOSTS,
    CONF_PASSPHRASE,
    CONF_PRIVATE_KEY,
    CONF_REPAIR_DELAY,
    CONF_VERIFY_HOST_KEY,
    DEFAULT_HEALTH_CHECK_COMMAND,
    DEFAULT_HEALTH_CHECK_INTERVAL,
    DEFAULT_HEALTH_CHECK_MODE,
    DEFAULT_KEY_PATH,
    DEFAULT_PORT,
    DEFAULT_REPAIR_DELAY,
    DEFAULT_USERNAME,
    DOMAIN,
    HEALTH_CHECK_ACTIVE,
    HEALTH_CHECK_PASSIVE,
)
from .lookup import async_get_ssh_host

_LOGGER = logging.getLogger(__name__)

SECRET_KEYS = (CONF_PRIVATE_KEY, CONF_PASSPHRASE, CONF_PASSWORD)
MULTILINE = TextSelector(TextSelectorConfig(multiline=True))
SECRET = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _suggested(defaults: dict[str, Any], key: str) -> dict[str, Any]:
    value = defaults.get(key)
    return {"description": {"suggested_value": value}} if value not in (None, "") else {}


def _schema(defaults: dict[str, Any], *, reconfigure: bool = False) -> vol.Schema:
    """Return the host form; secrets are never pre-filled."""
    return vol.Schema(
        {
            vol.Optional(CONF_NAME, **_suggested(defaults, CONF_NAME)): TextSelector(),
            vol.Required(CONF_HOST, **_suggested(defaults, CONF_HOST)): TextSelector(),
            vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): NumberSelector(
                NumberSelectorConfig(min=1, max=65535, mode=NumberSelectorMode.BOX)
            ),
            vol.Required(
                CONF_USERNAME, default=defaults.get(CONF_USERNAME, DEFAULT_USERNAME)
            ): TextSelector(),
            vol.Optional(
                CONF_KEY_PATH,
                **_suggested(defaults, CONF_KEY_PATH)
                if reconfigure
                else {"description": {"suggested_value": DEFAULT_KEY_PATH}},
            ): TextSelector(),
            vol.Optional(CONF_PRIVATE_KEY): MULTILINE,
            vol.Optional(CONF_PASSPHRASE): SECRET,
            vol.Optional(CONF_PASSWORD): SECRET,
            vol.Required(
                CONF_VERIFY_HOST_KEY, default=defaults.get(CONF_VERIFY_HOST_KEY, True)
            ): BooleanSelector(),
            vol.Optional(CONF_KNOWN_HOSTS, **_suggested(defaults, CONF_KNOWN_HOSTS)): MULTILINE,
            vol.Optional(CONF_FALLBACK_HOSTS, **_suggested(defaults, CONF_FALLBACK_HOSTS)): (
                TextSelector(TextSelectorConfig(multiple=True))
            ),
            vol.Optional(CONF_JUMP_HOST, **_suggested(defaults, CONF_JUMP_HOST)): (
                ConfigEntrySelector(ConfigEntrySelectorConfig(integration=DOMAIN))
            ),
        }
    )


def _clean(user_input: dict[str, Any], previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Normalise form input; keep stored secrets the user left empty."""
    data = {k: v for k, v in user_input.items() if v not in (None, "")}
    data[CONF_HOST] = data[CONF_HOST].strip()
    data[CONF_PORT] = int(data[CONF_PORT])
    data[CONF_USERNAME] = data[CONF_USERNAME].strip()
    data[CONF_FALLBACK_HOSTS] = parse_hosts(data.get(CONF_FALLBACK_HOSTS))
    if previous:
        for key in SECRET_KEYS:
            if key not in data and previous.get(key):
                data[key] = previous[key]
    return data


class SshHostConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add or reconfigure an SSH host."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SshHostOptionsFlow:
        """Return the options flow."""
        return SshHostOptionsFlow()

    def __init__(self) -> None:
        self._pending: dict[str, Any] = {}

    async def _async_tunnel(self, data: dict[str, Any]) -> asyncssh.SSHClientConnection | None:
        if not data.get(CONF_JUMP_HOST):
            return None
        return await async_get_ssh_host(self.hass, data[CONF_JUMP_HOST]).async_get_connection()

    async def _async_test(self, data: dict[str, Any]) -> None:
        """Open a connection and run the health check command."""
        host = SshHost(
            self.hass,
            SshHostConfig.from_mapping(data),
            jump_resolver=lambda ref: async_get_ssh_host(self.hass, ref),
        )
        try:
            await host.async_run("true", timeout=15, check=True)
        finally:
            await host.async_close()

    async def _async_prepare(
        self, user_input: dict[str, Any], previous: dict[str, Any] | None
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """Validate input; returns data and errors. May set self._pending for TOFU."""
        errors: dict[str, str] = {}
        data = _clean(user_input, previous)
        if not any(data.get(k) for k in (CONF_KEY_PATH, CONF_PRIVATE_KEY, CONF_PASSWORD)):
            errors["base"] = "no_credentials"
            return data, errors
        try:
            if data[CONF_VERIFY_HOST_KEY] and not data.get(CONF_KNOWN_HOSTS):
                line = await async_fetch_host_key(
                    data[CONF_HOST],
                    data[CONF_PORT],
                    tunnel=await self._async_tunnel(data),
                    fallbacks=parse_hosts(data.get(CONF_FALLBACK_HOSTS)),
                )
                self._pending = {**data, CONF_KNOWN_HOSTS: line}
                return data, errors
            await self._async_test(data)
        except SshHostNotFoundError:
            errors[CONF_JUMP_HOST] = "jump_host_not_loaded"
        except SshHostAuthError as err:
            _LOGGER.debug("Authentication failed: %s", err)
            errors["base"] = "invalid_auth"
        except SshHostKeyError as err:
            _LOGGER.debug("Host key problem: %s", err)
            errors["base"] = "host_key_mismatch"
        except SshHostTimeoutError:
            errors["base"] = "timeout"
        except SshHostError as err:
            _LOGGER.debug("Cannot connect: %s", err)
            errors["base"] = "cannot_connect"
        return data, errors

    def _unique_id(self, data: dict[str, Any]) -> str:
        return f"{data[CONF_USERNAME]}@{data[CONF_HOST]}:{data[CONF_PORT]}".lower()

    def _title(self, data: dict[str, Any]) -> str:
        return data.get(CONF_NAME) or SshHostConfig.from_mapping(data).label

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the host and credentials."""
        errors: dict[str, str] = {}
        defaults = user_input or {}
        if user_input is not None:
            data, errors = await self._async_prepare(user_input, None)
            if not errors:
                await self.async_set_unique_id(self._unique_id(data))
                self._abort_if_unique_id_configured()
                if self._pending:
                    return await self.async_step_confirm_host_key()
                return self.async_create_entry(title=self._title(data), data=data)
        return self.async_show_form(step_id="user", data_schema=_schema(defaults), errors=errors)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change host, user or credentials of an existing host."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            previous = dict(entry.data)
            moved = (user_input[CONF_HOST].strip(), int(user_input[CONF_PORT])) != (
                previous[CONF_HOST],
                previous[CONF_PORT],
            )
            if moved and user_input.get(CONF_KNOWN_HOSTS) == previous.get(CONF_KNOWN_HOSTS):
                # The pinned key belongs to the old address: pin anew.
                user_input = {**user_input, CONF_KNOWN_HOSTS: ""}
            data, errors = await self._async_prepare(user_input, previous)
            if not errors:
                await self.async_set_unique_id(self._unique_id(data))
                self._abort_if_unique_id_mismatch(reason="wrong_host")
                if self._pending:
                    return await self.async_step_confirm_host_key()
                return self.async_update_and_abort(entry, title=self._title(data), data=data)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_schema(user_input or dict(entry.data), reconfigure=True),
            errors=errors,
        )

    async def async_step_confirm_host_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the fetched host key and pin it once the user accepts."""
        errors: dict[str, str] = {}
        data = self._pending
        if user_input is not None:
            try:
                await self._async_test(data)
            except SshHostAuthError:
                errors["base"] = "invalid_auth"
            except SshHostTimeoutError:
                errors["base"] = "timeout"
            except SshHostError as err:
                _LOGGER.debug("Cannot connect: %s", err)
                errors["base"] = "cannot_connect"
            if not errors:
                if self.source == "reconfigure":
                    return self.async_update_and_abort(
                        self._get_reconfigure_entry(), title=self._title(data), data=data
                    )
                return self.async_create_entry(title=self._title(data), data=data)
        return self.async_show_form(
            step_id="confirm_host_key",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                "host": SshHostConfig.from_mapping(data).label,
                "fingerprint": fingerprint(data[CONF_KNOWN_HOSTS]),
            },
        )


def _minutes(maximum: int, minimum: int = 0) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=minimum, max=maximum, step=1, unit_of_measurement="min", mode=NumberSelectorMode.BOX
        )
    )


class SshHostOptionsFlow(OptionsFlow):
    """Health check and repair settings."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            data = {
                CONF_HEALTH_CHECK_MODE: user_input[CONF_HEALTH_CHECK_MODE],
                CONF_HEALTH_CHECK_INTERVAL: int(
                    user_input.get(CONF_HEALTH_CHECK_INTERVAL, DEFAULT_HEALTH_CHECK_INTERVAL)
                ),
                CONF_HEALTH_CHECK_COMMAND: (
                    user_input.get(CONF_HEALTH_CHECK_COMMAND) or DEFAULT_HEALTH_CHECK_COMMAND
                ).strip(),
                CONF_REPAIR_DELAY: int(user_input[CONF_REPAIR_DELAY]),
                CONF_EPHEMERAL: bool(user_input.get(CONF_EPHEMERAL, False)),
            }
            return self.async_create_entry(data=data)

        options = self.config_entry.options
        active = {"field": CONF_HEALTH_CHECK_MODE, "value": HEALTH_CHECK_ACTIVE}
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_HEALTH_CHECK_MODE,
                    default=options.get(CONF_HEALTH_CHECK_MODE, DEFAULT_HEALTH_CHECK_MODE),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[HEALTH_CHECK_ACTIVE, HEALTH_CHECK_PASSIVE],
                        mode=SelectSelectorMode.LIST,
                        translation_key=CONF_HEALTH_CHECK_MODE,
                    )
                ),
                data_entry_flow.Required(
                    CONF_HEALTH_CHECK_INTERVAL,
                    default=options.get(CONF_HEALTH_CHECK_INTERVAL, DEFAULT_HEALTH_CHECK_INTERVAL),
                    visible=active,
                ): _minutes(1440, 1),
                data_entry_flow.Required(
                    CONF_HEALTH_CHECK_COMMAND,
                    default=options.get(CONF_HEALTH_CHECK_COMMAND, DEFAULT_HEALTH_CHECK_COMMAND),
                    visible=active,
                ): TextSelector(),
                vol.Required(
                    CONF_REPAIR_DELAY,
                    default=options.get(CONF_REPAIR_DELAY, DEFAULT_REPAIR_DELAY),
                ): _minutes(1440),
                vol.Required(
                    CONF_EPHEMERAL,
                    default=options.get(CONF_EPHEMERAL, False),
                ): BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
