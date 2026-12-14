"""Health of an SSH host and the repairs raised for it.

Every operation on the host reports its outcome (see ``SshHost.add_outcome_listener``).
In active mode the coordinator also runs the health check command on an
interval; in passive mode only the commands other integrations and
automations run count. A failure that lasts longer than the repair delay
raises a repair, which is removed again by the next success.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .client import (
    SshHostAuthError,
    SshHostError,
    SshHostKeyMismatchError,
    async_fetch_host_key,
    fingerprint,
)
from .const import (
    CONF_EPHEMERAL,
    CONF_HEALTH_CHECK_COMMAND,
    CONF_HEALTH_CHECK_INTERVAL,
    CONF_HEALTH_CHECK_MODE,
    CONF_REPAIR_DELAY,
    DEFAULT_HEALTH_CHECK_COMMAND,
    DEFAULT_HEALTH_CHECK_INTERVAL,
    DEFAULT_HEALTH_CHECK_MODE,
    DEFAULT_REPAIR_DELAY,
    DOMAIN,
    HEALTH_CHECK_ACTIVE,
    HEALTH_CHECK_TIMEOUT,
    ISSUE_AUTH_FAILED,
    ISSUE_HEALTH_CHECK_FAILED,
    ISSUE_HOST_KEY_CHANGED,
    ISSUE_UNREACHABLE,
    ISSUES,
)

if TYPE_CHECKING:
    from .client import SshHost

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True, frozen=True)
class SshHostHealth:
    """What the last operations on the host showed."""

    # None until the first operation; then whether the host answered.
    reachable: bool | None = None
    # Exit status of the last active health check, if any.
    healthy: bool | None = None
    # Duration of the last active health check.
    latency_ms: float | None = None
    last_contact: datetime | None = None
    last_error: str | None = None
    failing_since: datetime | None = None


class HealthCheckFailedError(SshHostError):
    """The health check command exited non-zero."""


def issue_id(kind: str, entry_id: str) -> str:
    """Return the repair issue id of ``kind`` for an entry."""
    return f"{kind}_{entry_id}"


@callback
def async_delete_issues(hass: HomeAssistant, entry_id: str, keep: str | None = None) -> None:
    """Remove the entry's repairs, except ``keep``."""
    for kind in ISSUES:
        if kind != keep:
            ir.async_delete_issue(hass, DOMAIN, issue_id(kind, entry_id))


class SshHostCoordinator(DataUpdateCoordinator[SshHostHealth]):
    """Track the host's health from command outcomes and raise repairs."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, host: SshHost) -> None:
        options = entry.options
        self.active = (
            options.get(CONF_HEALTH_CHECK_MODE, DEFAULT_HEALTH_CHECK_MODE) == HEALTH_CHECK_ACTIVE
        )
        interval = int(options.get(CONF_HEALTH_CHECK_INTERVAL, DEFAULT_HEALTH_CHECK_INTERVAL))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {host.label}",
            update_interval=timedelta(minutes=interval) if self.active and interval else None,
            always_update=False,
        )
        self.host = host
        self.health_command: str = (
            options.get(CONF_HEALTH_CHECK_COMMAND) or DEFAULT_HEALTH_CHECK_COMMAND
        )
        self.ephemeral = bool(options.get(CONF_EPHEMERAL, False))
        if self.ephemeral:
            ir.async_delete_issue(hass, DOMAIN, issue_id(ISSUE_UNREACHABLE, entry.entry_id))
        self.repair_delay = timedelta(
            minutes=int(options.get(CONF_REPAIR_DELAY, DEFAULT_REPAIR_DELAY))
        )
        self.data = SshHostHealth()
        self._error: SshHostError | None = None
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._raised: str | None = None

    @property
    def last_error(self) -> str | None:
        """Return the last error, for diagnostics."""
        return self.data.last_error

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Listen to the host's outcomes; returns the function that stops it."""
        remove = self.host.add_outcome_listener(self._on_outcome)
        remove_forwards = self.host.add_forward_listener(self.async_update_listeners)

        @callback
        def stop() -> None:
            remove()
            remove_forwards()
            self._cancel()

        return stop

    async def _async_update_data(self) -> SshHostHealth:
        """Run the health check command (active mode only)."""
        try:
            result = await self.host.async_run(self.health_command, timeout=HEALTH_CHECK_TIMEOUT)
        except SshHostError:
            # Already recorded by the outcome listener.
            return self.data
        latency = round(result.duration * 1000, 1)
        if result.ok:
            if isinstance(self._error, HealthCheckFailedError):
                self._clear()
            return replace(self.data, healthy=True, latency_ms=latency)
        output = (result.stderr or result.stdout).strip()[-300:]
        self._on_failure(
            HealthCheckFailedError(
                f"`{self.health_command}` exited with {result.exit_status}: {output}"
            ),
            reachable=True,
        )
        return replace(self.data, healthy=False, latency_ms=latency)

    # ------------------------------------------------------------------
    # Outcomes
    # ------------------------------------------------------------------

    @callback
    def _on_outcome(self, error: SshHostError | None) -> None:
        if error is None:
            self._on_success()
        else:
            self._on_failure(error, reachable=False)

    @callback
    def _on_success(self) -> None:
        now = dt_util.utcnow()
        self.async_set_updated_data(replace(self.data, reachable=True, last_contact=now))
        # A failing health check only clears when the check itself passes.
        if self._error is not None and not isinstance(self._error, HealthCheckFailedError):
            self._clear()

    @callback
    def _clear(self) -> None:
        """Forget the failure and remove its repair."""
        if self._raised:
            _LOGGER.info("%s works again", self.host.label)
        self._cancel()
        self._error = None
        self._raised = None
        async_delete_issues(self.hass, self.config_entry.entry_id)
        self.async_set_updated_data(replace(self.data, last_error=None, failing_since=None))

    @callback
    def _on_failure(self, error: SshHostError, *, reachable: bool) -> None:
        now = dt_util.utcnow()
        self._error = error
        failing_since = self.data.failing_since or now
        self.async_set_updated_data(
            replace(
                self.data,
                reachable=reachable,
                last_contact=now if reachable else self.data.last_contact,
                last_error=str(error),
                failing_since=failing_since,
            )
        )
        remaining = (failing_since + self.repair_delay - now).total_seconds()
        if remaining <= 0:
            self._cancel()
            self._raise_soon()
        elif self._cancel_timer is None:
            self._cancel_timer = async_call_later(self.hass, remaining, self._on_timer)

    @callback
    def _on_timer(self, _now: datetime) -> None:
        self._cancel_timer = None
        if self._error is not None:
            self._raise_soon()

    @callback
    def _cancel(self) -> None:
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None

    @callback
    def _raise_soon(self) -> None:
        self.config_entry.async_create_background_task(
            self.hass, self._async_raise(), f"{DOMAIN} repair {self.host.label}"
        )

    # ------------------------------------------------------------------
    # Repairs
    # ------------------------------------------------------------------

    async def _async_raise(self) -> None:
        error = self._error
        if error is None:
            return
        entry = self.config_entry
        placeholders = {
            "name": entry.title,
            "target": self.host.label,
            "error": str(error),
            "since": dt_util.as_local(self.data.failing_since or dt_util.utcnow()).strftime(
                "%Y-%m-%d %H:%M"
            ),
        }
        data: dict[str, str] | None = None
        if isinstance(error, SshHostKeyMismatchError):
            kind = ISSUE_HOST_KEY_CHANGED
            line = await self._async_presented_key()
            placeholders["fingerprint"] = (
                fingerprint(line) if line else "unknown (host unreachable)"
            )
            try:
                placeholders["pinned"] = fingerprint(self.host.config.known_hosts.splitlines()[0])
            except (IndexError, ValueError):
                placeholders["pinned"] = "unknown"
            if line:
                data = {"entry_id": entry.entry_id, "known_hosts": line}
        elif isinstance(error, SshHostAuthError):
            kind = ISSUE_AUTH_FAILED
        elif isinstance(error, HealthCheckFailedError):
            kind = ISSUE_HEALTH_CHECK_FAILED
            placeholders["command"] = self.health_command
        else:
            kind = ISSUE_UNREACHABLE
            if self.ephemeral:
                # Not always on: being offline is expected, not a problem.
                ir.async_delete_issue(self.hass, DOMAIN, issue_id(kind, entry.entry_id))
                _LOGGER.debug("%s is unreachable (not always on): %s", self.host.label, error)
                return
        if self._error is None:
            return  # recovered while fetching the key
        async_delete_issues(self.hass, entry.entry_id, keep=kind)
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id(kind, entry.entry_id),
            is_fixable=data is not None,
            is_persistent=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=kind,
            translation_placeholders=placeholders,
            data=data,
        )
        self._raised = kind
        _LOGGER.warning("%s: raised repair %s: %s", self.host.label, kind, error)

    async def _async_presented_key(self) -> str | None:
        """Return the known_hosts line of the key the host presents now."""
        cfg = self.host.config
        tunnel = None
        try:
            if cfg.jump_host and self.host._jump_resolver is not None:
                tunnel = await self.host._jump_resolver(cfg.jump_host).async_get_connection()
            return await async_fetch_host_key(
                cfg.host, cfg.port, tunnel=tunnel, fallbacks=cfg.fallback_hosts
            )
        except SshHostError as err:
            _LOGGER.debug("%s: cannot fetch the presented host key: %s", cfg.label, err)
            return None
