"""Shared asyncssh connection to one SSH host.

This module is the public contract for other integrations. Resolve a host with
``custom_components.ssh_host.async_get_ssh_host`` (or read
``ConfigEntry.runtime_data`` of a loaded ``ssh_host`` entry) and use:

* ``await host.async_run(command, stdin=None, timeout=60, check=False)``
* ``await host.async_forward_local_port(dest_host, dest_port)``
* ``await host.async_get_connection()`` for anything else asyncssh offers

The connection is opened on first use, shared by all callers and reopened
transparently after it drops. Never close it from a consumer.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import asyncssh
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import (
    CONF_CONNECT_TIMEOUT,
    CONF_JUMP_HOST,
    CONF_KEEPALIVE,
    CONF_KEY_PATH,
    CONF_KNOWN_HOSTS,
    CONF_PASSPHRASE,
    CONF_PRIVATE_KEY,
    CONF_VERIFY_HOST_KEY,
    DEFAULT_COMMAND_TIMEOUT,
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_KEEPALIVE,
    DEFAULT_PORT,
    DEFAULT_USERNAME,
)

_LOGGER = logging.getLogger(__name__)


class SshHostError(HomeAssistantError):
    """Base error of the SSH Host integration."""


class SshHostConnectionError(SshHostError):
    """The host could not be reached or the connection dropped."""


class SshHostAuthError(SshHostError):
    """The host rejected the credentials."""


class SshHostKeyError(SshHostError):
    """The host key does not match the pinned key."""


class SshHostTimeoutError(SshHostError):
    """Connecting or running a command took too long."""


class SshHostNotFoundError(SshHostError):
    """No loaded ssh_host config entry matches the reference."""


class SshCommandError(SshHostError):
    """A command run with ``check=True`` exited non-zero."""

    def __init__(self, result: SshCommandResult) -> None:
        super().__init__(
            f"Command exited with status {result.exit_status}: {result.stderr.strip()[:200]}"
        )
        self.result = result


@dataclass(slots=True, frozen=True)
class SshCommandResult:
    """Outcome of a remote command."""

    stdout: str
    stderr: str
    exit_status: int | None
    duration: float

    @property
    def ok(self) -> bool:
        """Return True when the command exited with status 0."""
        return self.exit_status == 0

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "stdout": self.stdout,
            "stderr": self.stderr,
            "exit_status": self.exit_status,
            "duration": round(self.duration, 3),
        }


@dataclass(slots=True)
class SshHostConfig:
    """Connection settings of one SSH host."""

    name: str
    host: str
    port: int = DEFAULT_PORT
    username: str = DEFAULT_USERNAME
    key_path: str | None = None
    private_key: str | None = None
    passphrase: str | None = None
    password: str | None = None
    verify_host_key: bool = True
    known_hosts: str | None = None
    jump_host: str | None = None
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT
    keepalive: float = DEFAULT_KEEPALIVE
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> SshHostConfig:
        """Build a config from config entry data and options."""
        return cls(
            name=data.get(CONF_NAME) or data[CONF_HOST],
            host=data[CONF_HOST],
            port=int(data.get(CONF_PORT) or DEFAULT_PORT),
            username=data.get(CONF_USERNAME) or DEFAULT_USERNAME,
            key_path=(data.get(CONF_KEY_PATH) or "").strip() or None,
            private_key=(data.get(CONF_PRIVATE_KEY) or "").strip() or None,
            passphrase=data.get(CONF_PASSPHRASE) or None,
            password=data.get(CONF_PASSWORD) or None,
            verify_host_key=data.get(CONF_VERIFY_HOST_KEY, True),
            known_hosts=(data.get(CONF_KNOWN_HOSTS) or "").strip() or None,
            jump_host=data.get(CONF_JUMP_HOST) or None,
            connect_timeout=float(data.get(CONF_CONNECT_TIMEOUT) or DEFAULT_CONNECT_TIMEOUT),
            keepalive=float(data.get(CONF_KEEPALIVE) or DEFAULT_KEEPALIVE),
        )

    @property
    def label(self) -> str:
        """Return ``user@host[:port]`` for logs and titles."""
        suffix = "" if self.port == DEFAULT_PORT else f":{self.port}"
        return f"{self.username}@{self.host}{suffix}"

    @property
    def known_hosts_pattern(self) -> str:
        """Return the known_hosts host pattern for this host and port."""
        return self.host if self.port == DEFAULT_PORT else f"[{self.host}]:{self.port}"


# Pin the strongest key type the server offers rather than asyncssh's default pick.
HOST_KEY_PREFERENCE = [
    "ssh-ed25519",
    "ecdsa-sha2-nistp521",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp256",
    "rsa-sha2-512",
    "rsa-sha2-256",
    "ssh-rsa",
]

JumpResolver = Callable[[str], "SshHost"]


def _load_client_keys(config: SshHostConfig) -> list[asyncssh.SSHKey]:
    """Load the configured private keys. Blocking: run in the executor."""
    keys: list[asyncssh.SSHKey] = []
    try:
        if config.private_key:
            keys.append(asyncssh.import_private_key(config.private_key, config.passphrase))
        if config.key_path:
            keys.append(asyncssh.read_private_key(config.key_path, config.passphrase))
    except (asyncssh.KeyImportError, OSError, ValueError) as err:
        raise SshHostAuthError(f"Cannot load the SSH private key: {err}") from err
    return keys


def _translate(err: BaseException, label: str) -> SshHostError:
    """Map an asyncssh or OS error to an SshHostError."""
    if isinstance(err, SshHostError):
        return err
    if isinstance(err, asyncssh.PermissionDenied):
        return SshHostAuthError(f"{label}: authentication failed")
    if isinstance(err, asyncssh.HostKeyNotVerifiable):
        return SshHostKeyError(f"{label}: host key does not match the pinned key")
    if isinstance(err, TimeoutError):
        return SshHostTimeoutError(f"{label}: timed out")
    return SshHostConnectionError(f"{label}: {err}")


class SshHost:
    """One SSH host with a lazily opened, shared connection."""

    def __init__(
        self,
        hass: HomeAssistant,
        config: SshHostConfig,
        jump_resolver: JumpResolver | None = None,
        entry_id: str | None = None,
    ) -> None:
        self.hass = hass
        self.config = config
        self.entry_id = entry_id
        self._jump_resolver = jump_resolver
        self._conn: asyncssh.SSHClientConnection | None = None
        self._lock = asyncio.Lock()
        self._client_keys: list[asyncssh.SSHKey] | None = None
        self._closed = False
        # Set by the integration; holds the health-check coordinator.
        self.coordinator: Any = None

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def name(self) -> str:
        """Return the display name."""
        return self.config.name

    @property
    def label(self) -> str:
        """Return ``user@host[:port]``."""
        return self.config.label

    @property
    def is_connected(self) -> bool:
        """Return True while a connection is open."""
        return self._conn is not None and not self._conn.is_closed()

    # ------------------------------------------------------------------
    # Connection handling
    # ------------------------------------------------------------------

    async def _async_connect_kwargs(self) -> dict[str, Any]:
        cfg = self.config
        if self._client_keys is None:
            self._client_keys = await self.hass.async_add_executor_job(_load_client_keys, cfg)

        known_hosts: Any = None
        if cfg.verify_host_key:
            if not cfg.known_hosts:
                raise SshHostKeyError(
                    f"{cfg.label}: no host key is pinned; reconfigure the host or disable "
                    "host key verification"
                )
            try:
                known_hosts = asyncssh.import_known_hosts(cfg.known_hosts)
            except (ValueError, asyncssh.Error) as err:
                raise SshHostKeyError(f"{cfg.label}: invalid known_hosts: {err}") from err

        kwargs: dict[str, Any] = {
            "port": cfg.port,
            "username": cfg.username,
            "known_hosts": known_hosts,
            "client_keys": self._client_keys or None,
            "password": cfg.password,
            "agent_path": None,
            "config": None,
            "keepalive_interval": cfg.keepalive or None,
            "keepalive_count_max": 3,
            "connect_timeout": cfg.connect_timeout,
        }
        if cfg.jump_host:
            if self._jump_resolver is None:
                raise SshHostConnectionError(f"{cfg.label}: jump host cannot be resolved")
            jump = self._jump_resolver(cfg.jump_host)
            if jump is self:
                raise SshHostConnectionError(f"{cfg.label}: a host cannot be its own jump host")
            kwargs["tunnel"] = await jump.async_get_connection()
        return kwargs

    async def async_get_connection(self) -> asyncssh.SSHClientConnection:
        """Return the shared connection, opening it if needed."""
        if self.is_connected:
            return self._conn  # type: ignore[return-value]
        async with self._lock:
            if self.is_connected:
                return self._conn  # type: ignore[return-value]
            self._closed = False
            try:
                kwargs = await self._async_connect_kwargs()
                async with asyncio.timeout(self.config.connect_timeout + 5):
                    self._conn = await asyncssh.connect(self.config.host, **kwargs)
            except (asyncssh.Error, OSError, TimeoutError, ValueError) as err:
                raise _translate(err, self.label) from err
            _LOGGER.debug("Connected to %s", self.label)
            return self._conn

    async def async_close(self) -> None:
        """Close the shared connection (owner only)."""
        self._closed = True
        conn, self._conn = self._conn, None
        if conn is None:
            return
        conn.close()
        try:
            async with asyncio.timeout(5):
                await conn.wait_closed()
        except (TimeoutError, asyncssh.Error, OSError):
            pass

    def invalidate_keys(self) -> None:
        """Forget cached keys so they are re-read on the next connection."""
        self._client_keys = None

    # ------------------------------------------------------------------
    # Operations
    # ------------------------------------------------------------------

    async def async_run(
        self,
        command: str,
        *,
        stdin: str | bytes | None = None,
        timeout: float | None = DEFAULT_COMMAND_TIMEOUT,
        check: bool = False,
        encoding: str | None = "utf-8",
    ) -> SshCommandResult:
        """Run ``command`` and return its output.

        Retries once on a fresh connection when the shared one turns out to be
        dead. With ``encoding=None`` stdout and stderr are bytes.
        """
        result = await self._async_with_retry(
            lambda conn: self._async_run_once(conn, command, stdin, timeout, encoding)
        )
        if check and not result.ok:
            raise SshCommandError(result)
        return result

    async def _async_run_once(
        self,
        conn: asyncssh.SSHClientConnection,
        command: str,
        stdin: str | bytes | None,
        timeout: float | None,
        encoding: str | None,
    ) -> SshCommandResult:
        started = time.monotonic()
        try:
            completed = await conn.run(
                command, input=stdin, check=False, timeout=timeout, encoding=encoding
            )
        except asyncssh.TimeoutError as err:
            raise SshHostTimeoutError(f"{self.label}: command timed out after {timeout}s") from err
        empty: str | bytes = "" if encoding else b""
        return SshCommandResult(
            stdout=completed.stdout if completed.stdout is not None else empty,
            stderr=completed.stderr if completed.stderr is not None else empty,
            exit_status=completed.exit_status,
            duration=time.monotonic() - started,
        )

    async def async_forward_local_port(
        self,
        dest_host: str,
        dest_port: int,
        listen_host: str = "127.0.0.1",
        listen_port: int = 0,
    ) -> asyncssh.SSHListener:
        """Forward a local port to ``dest_host:dest_port`` as seen from the host.

        The caller owns the returned listener and must ``close()`` it. It stops
        working when the shared connection drops; check ``host.is_connected``
        and forward again after a reconnect.
        """
        return await self._async_with_retry(
            lambda conn: conn.forward_local_port(listen_host, listen_port, dest_host, dest_port)
        )

    async def _async_with_retry(
        self, func: Callable[[asyncssh.SSHClientConnection], Awaitable[Any]]
    ) -> Any:
        for attempt in (1, 2):
            conn = await self.async_get_connection()
            try:
                return await func(conn)
            except SshHostError:
                raise
            except (asyncssh.ChannelOpenError, asyncssh.ConnectionLost, BrokenPipeError) as err:
                # Stale shared connection: drop it and try once more.
                if self._conn is conn:
                    self._conn = None
                conn.close()
                if attempt == 2:
                    raise _translate(err, self.label) from err
                _LOGGER.debug("Connection to %s was stale, reconnecting: %s", self.label, err)
            except (asyncssh.Error, OSError, TimeoutError) as err:
                raise _translate(err, self.label) from err
        raise SshHostConnectionError(self.label)  # pragma: no cover


async def async_fetch_host_key(
    host: str,
    port: int,
    timeout: float = DEFAULT_CONNECT_TIMEOUT,
    tunnel: asyncssh.SSHClientConnection | None = None,
) -> str:
    """Return a known_hosts line with the server's current host key."""
    pattern = host if port == DEFAULT_PORT else f"[{host}]:{port}"
    kwargs: dict[str, Any] = {
        "port": port,
        "config": None,
        "server_host_key_algs": HOST_KEY_PREFERENCE,
    }
    if tunnel is not None:
        kwargs["tunnel"] = tunnel
    try:
        async with asyncio.timeout(timeout):
            key = await asyncssh.get_server_host_key(host, **kwargs)
    except (asyncssh.Error, OSError, TimeoutError) as err:
        raise _translate(err, f"{host}:{port}") from err
    if key is None:
        raise SshHostKeyError(f"{host}:{port}: server sent no host key")
    public = key.export_public_key("openssh").decode().split()
    return f"{pattern} {public[0]} {public[1]}"
