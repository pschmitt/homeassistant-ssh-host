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
from datetime import datetime
from pathlib import Path
from typing import Any

import asyncssh
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CONNECT_TIMEOUT,
    CONF_FALLBACK_HOSTS,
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


class SshHostKeyMismatchError(SshHostKeyError):
    """The host presented a key other than the pinned one."""


class SshHostTimeoutError(SshHostError):
    """Connecting or running a command took too long."""


class SshCommandTimeoutError(SshHostTimeoutError):
    """The command ran but did not finish in time; the host itself answered."""


class SshTransferError(SshHostError):
    """A file copy failed on the host (missing file, no permission, ...).

    The host itself answered, so this does not count against its health.
    """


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
    fallback_hosts: list[str] = field(default_factory=list)
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT
    keepalive: float = DEFAULT_KEEPALIVE
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> SshHostConfig:
        """Build a config from config entry data and options."""
        config = cls(
            name=data.get(CONF_NAME) or "",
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
            fallback_hosts=parse_hosts(data.get(CONF_FALLBACK_HOSTS)),
            connect_timeout=float(data.get(CONF_CONNECT_TIMEOUT) or DEFAULT_CONNECT_TIMEOUT),
            keepalive=float(data.get(CONF_KEEPALIVE) or DEFAULT_KEEPALIVE),
        )
        # Without a name the device is called user@host[:port].
        if not config.name:
            config.name = config.label
        return config

    @property
    def label(self) -> str:
        """Return ``user@host[:port]`` for logs and titles."""
        suffix = "" if self.port == DEFAULT_PORT else f":{self.port}"
        return f"{self.username}@{self.host}{suffix}"

    @property
    def hosts(self) -> list[str]:
        """Return the host followed by its fallbacks."""
        return [self.host, *(h for h in self.fallback_hosts if h != self.host)]

    @property
    def known_hosts_pattern(self) -> str:
        """Return the known_hosts host pattern for this host and port."""
        return self.host if self.port == DEFAULT_PORT else f"[{self.host}]:{self.port}"


def parse_hosts(value: Any) -> list[str]:
    """Return fallback hosts from a list or a comma, space or newline separated string."""
    if not value:
        return []
    items = value if isinstance(value, list | tuple) else str(value).replace(",", " ").split()
    return [h.strip() for h in items if h and h.strip()]


def trusted_host_keys(known_hosts: str) -> list[asyncssh.SSHKey]:
    """Return the keys of known_hosts lines, whatever host pattern they name.

    The pinned keys belong to the machine, so they are valid for every address
    of it (its fallback hosts too).
    """
    keys = []
    for line in known_hosts.splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        if parts[0].startswith("@"):
            raise ValueError(f"unsupported marker {parts[0]}")
        if len(parts) < 3:
            raise ValueError(f"invalid line: {line!r}")
        keys.append(asyncssh.import_public_key(f"{parts[1]} {parts[2]}"))
    if not keys:
        raise ValueError("no host key")
    return keys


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
OutcomeListener = Callable[["SshHostError | None"], None]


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
        return SshHostKeyMismatchError(f"{label}: host key does not match the pinned key")
    if isinstance(err, TimeoutError):
        return SshHostTimeoutError(f"{label}: timed out")
    return SshHostConnectionError(f"{label}: {err}")


def _worst(errors: list[SshHostError]) -> SshHostError:
    """Return the error that matters most when every address failed."""
    for kind in (SshHostKeyMismatchError, SshHostAuthError, SshHostKeyError):
        for err in errors:
            if isinstance(err, kind):
                return err
    if len(errors) == 1:
        return errors[0]
    return SshHostConnectionError("; ".join(str(e) for e in errors))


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
        self._outcome_listeners: list[OutcomeListener] = []
        # The address of the last successful connection (host or a fallback).
        self.connected_host: str | None = None
        self._forwards: list[SshForward] = []
        self._forward_listeners: list[Callable[[], None]] = []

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
                known_hosts = (trusted_host_keys(cfg.known_hosts), [], [])
            except (ValueError, asyncssh.Error, asyncssh.KeyImportError) as err:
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
            except (asyncssh.Error, OSError, TimeoutError, ValueError) as err:
                raise _translate(err, self.label) from err
            # The host that worked last goes first, then the configured order.
            hosts = self.config.hosts
            if self.connected_host in hosts:
                hosts.remove(self.connected_host)
                hosts.insert(0, self.connected_host)
            errors: list[SshHostError] = []
            for host in hosts:
                try:
                    async with asyncio.timeout(self.config.connect_timeout + 5):
                        self._conn = await asyncssh.connect(host, **kwargs)
                except (asyncssh.Error, OSError, TimeoutError, ValueError) as err:
                    errors.append(_translate(err, f"{self.config.username}@{host}"))
                    _LOGGER.debug("%s: %s failed: %s", self.label, host, err)
                    continue
                self.connected_host = host
                break
            else:
                raise _worst(errors)
            _LOGGER.debug("Connected to %s via %s", self.label, self.connected_host)
            conn = self._conn
            self.hass.async_create_background_task(
                self._async_watch(conn), f"ssh_host watch {self.label}", eager_start=False
            )
            if any(not f.is_active for f in self._forwards):
                self.hass.async_create_background_task(
                    self._async_reopen_forwards(), f"ssh_host reopen forwards {self.label}"
                )
            return conn

    async def async_close(self) -> None:
        """Close the shared connection (owner only)."""
        self._closed = True
        for forward in self.forwards:
            forward.close_listener()
        self._forwards.clear()
        conn, self._conn = self._conn, None
        if conn is None:
            return
        conn.close()
        try:
            async with asyncio.timeout(5):
                await conn.wait_closed()
        except (TimeoutError, asyncssh.Error, OSError):
            pass

    def add_outcome_listener(self, listener: OutcomeListener) -> Callable[[], None]:
        """Call ``listener(error)`` after every operation; ``error`` is None on success.

        Command failures (non-zero exit, command timeout) count as success: the
        host answered. Returns a function that removes the listener.
        """
        self._outcome_listeners.append(listener)
        return lambda: self._outcome_listeners.remove(listener)

    def _report(self, error: SshHostError | None) -> None:
        for listener in list(self._outcome_listeners):
            try:
                listener(error)
            except Exception:  # pragma: no cover - a listener must not break callers
                _LOGGER.exception("SSH host outcome listener failed")

    # ------------------------------------------------------------------
    # Managed port forwards
    # ------------------------------------------------------------------

    @property
    def forwards(self) -> list[SshForward]:
        """Return the managed forwards."""
        return list(self._forwards)

    def add_forward_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener()`` whenever a managed forward opens, closes or fails."""
        self._forward_listeners.append(listener)
        return lambda: self._forward_listeners.remove(listener)

    def _forwards_changed(self) -> None:
        for listener in list(self._forward_listeners):
            listener()

    async def async_open_forward(
        self,
        kind: str,
        dest_host: str,
        dest_port: int,
        *,
        listen_host: str | None = None,
        listen_port: int = 0,
        owner: str = "",
    ) -> SshForward:
        """Open a managed forward and return it.

        ``kind`` is ``"local"`` (a port on Home Assistant reaches
        ``dest_host:dest_port`` as seen from the host, like ``ssh -L``) or
        ``"remote"`` (a port on the host reaches ``dest_host:dest_port`` as seen
        from Home Assistant, like ``ssh -R``). The forward is reopened by
        ``SshForward.async_ensure()`` and after every reconnect; close it with
        ``SshForward.async_close()``. ``owner`` names the user in diagnostics.
        """
        if kind not in (FORWARD_LOCAL, FORWARD_REMOTE):
            raise ValueError(f"unknown forward kind {kind!r}")
        forward = SshForward(
            self,
            kind,
            listen_host or ("127.0.0.1" if kind == FORWARD_LOCAL else "localhost"),
            listen_port,
            dest_host,
            dest_port,
            owner,
        )
        self._forwards.append(forward)
        try:
            await forward.async_ensure()
        except SshHostError:
            self._forwards.remove(forward)
            self._forwards_changed()
            raise
        return forward

    async def _async_watch(self, conn: asyncssh.SSHClientConnection) -> None:
        """Notice a dropped connection; reconnect while forwards depend on it."""
        try:
            await conn.wait_closed()
        except (asyncssh.Error, OSError):
            pass
        if self._closed or conn is not self._conn:
            return
        _LOGGER.debug("Connection to %s closed", self.label)
        self._forwards_changed()
        delay = 5
        while self._forwards and not self._closed and not self.is_connected:
            await asyncio.sleep(delay)
            if self._closed or self.is_connected:
                break
            try:
                await self._async_with_retry(_noop)
            except SshHostError as err:
                _LOGGER.debug("%s: reconnect for forwards failed: %s", self.label, err)
                delay = min(delay * 2, 300)

    async def _async_reopen_forwards(self) -> None:
        for forward in self.forwards:
            if not forward.is_active:
                try:
                    await forward.async_ensure()
                except SshHostError as err:
                    _LOGGER.debug("%s: cannot reopen %s: %s", self.label, forward, err)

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
        tty: bool = False,
    ) -> SshCommandResult:
        """Run ``command`` and return its output.

        Retries once on a fresh connection when the shared one turns out to be
        dead. With ``encoding=None`` stdout and stderr are bytes. ``tty``
        requests a pseudo-terminal, like ``ssh -t``; stderr then arrives on
        stdout.
        """
        result = await self._async_with_retry(
            lambda conn: self._async_run_once(conn, command, stdin, timeout, encoding, tty)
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
        tty: bool = False,
    ) -> SshCommandResult:
        started = time.monotonic()
        try:
            completed = await conn.run(
                command,
                input=stdin,
                check=False,
                timeout=timeout,
                encoding=encoding,
                **({"term_type": "xterm"} if tty else {}),
            )
        except asyncssh.TimeoutError as err:
            raise SshCommandTimeoutError(
                f"{self.label}: command timed out after {timeout}s"
            ) from err
        empty: str | bytes = "" if encoding else b""
        return SshCommandResult(
            stdout=completed.stdout if completed.stdout is not None else empty,
            stderr=completed.stderr if completed.stderr is not None else empty,
            exit_status=completed.exit_status,
            duration=time.monotonic() - started,
        )

    async def async_upload(
        self,
        local_path: str | Path,
        remote_path: str,
        *,
        recurse: bool = False,
        preserve: bool = False,
    ) -> None:
        """Copy a local file (or with ``recurse`` a directory) to the host via SCP."""

        async def _copy(conn: asyncssh.SSHClientConnection) -> None:
            try:
                await asyncssh.scp(
                    str(local_path), (conn, remote_path), recurse=recurse, preserve=preserve
                )
            except asyncssh.SFTPError as err:
                raise SshTransferError(f"{self.label}: {err.reason}") from err

        await self._async_with_retry(_copy)

    async def async_download(
        self,
        remote_path: str,
        local_path: str | Path,
        *,
        recurse: bool = False,
        preserve: bool = False,
    ) -> None:
        """Copy a file (or with ``recurse`` a directory) from the host via SCP."""

        async def _copy(conn: asyncssh.SSHClientConnection) -> None:
            try:
                await asyncssh.scp(
                    (conn, remote_path), str(local_path), recurse=recurse, preserve=preserve
                )
            except asyncssh.SFTPError as err:
                raise SshTransferError(f"{self.label}: {err.reason}") from err

        await self._async_with_retry(_copy)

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
        try:
            result = await self._async_with_retry_inner(func)
        except (SshCommandTimeoutError, SshTransferError):
            self._report(None)
            raise
        except SshHostError as err:
            self._report(err)
            raise
        self._report(None)
        return result

    async def _async_with_retry_inner(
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
    fallbacks: list[str] | None = None,
) -> str:
    """Return a known_hosts line with the server's current host key.

    Tries ``host``, then ``fallbacks``; the line always names ``host``.
    """
    pattern = host if port == DEFAULT_PORT else f"[{host}]:{port}"
    errors: list[SshHostError] = []
    for address in [host, *(fallbacks or [])]:
        try:
            line = await _async_fetch_host_key(address, port, timeout, tunnel)
        except SshHostError as err:
            errors.append(err)
            continue
        return f"{pattern} {line.split(maxsplit=1)[1]}"
    raise _worst(errors)


async def _async_fetch_host_key(
    host: str,
    port: int,
    timeout: float,
    tunnel: asyncssh.SSHClientConnection | None,
) -> str:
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


def fingerprint(known_hosts_line: str) -> str:
    """Return ``type SHA256:...`` for a known_hosts line."""
    _pattern, key_type, key_b64 = known_hosts_line.split()[:3]
    key = asyncssh.import_public_key(f"{key_type} {key_b64}")
    return f"{key_type} {key.get_fingerprint('sha256')}"


async def _noop(conn: asyncssh.SSHClientConnection) -> None:
    """Operation that only needs the connection to be open."""


FORWARD_LOCAL = "local"
FORWARD_REMOTE = "remote"


class SshForward:
    """A local (-L) or remote (-R) port forward over the shared connection."""

    def __init__(
        self,
        host: SshHost,
        kind: str,
        listen_host: str,
        listen_port: int,
        dest_host: str,
        dest_port: int,
        owner: str,
    ) -> None:
        self.host = host
        self.kind = kind
        self.listen_host = listen_host
        self.requested_port = listen_port
        self.dest_host = dest_host
        self.dest_port = dest_port
        self.owner = owner
        self.port: int | None = None
        self.opened_at: datetime | None = None
        self.last_error: str | None = None
        self._listener: asyncssh.SSHListener | None = None
        self._conn: asyncssh.SSHClientConnection | None = None
        self._lock = asyncio.Lock()

    def __repr__(self) -> str:
        return f"<SshForward {self.description}>"

    @property
    def description(self) -> str:
        """Return ``listen -> dest`` with the side each address is on."""
        port = self.port or self.requested_port
        if self.kind == FORWARD_LOCAL:
            return f"HA {self.listen_host}:{port} -> {self.dest_host}:{self.dest_port} on host"
        return f"host {self.listen_host}:{port} -> {self.dest_host}:{self.dest_port} from HA"

    @property
    def is_active(self) -> bool:
        """Return True while the listener and its connection are up."""
        return (
            self._listener is not None
            and self._conn is not None
            and not self._conn.is_closed()
            and self._conn is self.host._conn
        )

    async def async_ensure(self) -> int:
        """Open the forward if it is down; return the listening port."""
        if self.is_active:
            return self.port  # type: ignore[return-value]
        async with self._lock:
            if self.is_active:
                return self.port  # type: ignore[return-value]
            self.close_listener()
            # Keep the port a reopened forward listens on stable.
            port = self.port or self.requested_port

            async def _open(conn: asyncssh.SSHClientConnection) -> asyncssh.SSHListener:
                if self.kind == FORWARD_LOCAL:
                    return await conn.forward_local_port(
                        self.listen_host, port, self.dest_host, self.dest_port
                    )
                return await conn.forward_remote_port(
                    self.listen_host, port, self.dest_host, self.dest_port
                )

            try:
                listener = await self.host._async_with_retry(_open)
            except SshHostError as err:
                self.last_error = str(err)
                self.host._forwards_changed()
                raise
            except (asyncssh.Error, OSError) as err:
                self.last_error = str(err)
                self.host._forwards_changed()
                raise SshHostConnectionError(f"{self.host.label}: {self}: {err}") from err
            self._listener = listener
            self._conn = self.host._conn
            self.port = listener.get_port()
            self.opened_at = dt_util.utcnow()
            self.last_error = None
            _LOGGER.debug("%s: opened %s", self.host.label, self.description)
            self.host._forwards_changed()
            return self.port

    def close_listener(self) -> None:
        if self._listener is not None:
            self._listener.close()
        self._listener = None
        self._conn = None

    async def async_close(self) -> None:
        """Close the forward and stop managing it."""
        self.close_listener()
        if self in self.host._forwards:
            self.host._forwards.remove(self)
        self.host._forwards_changed()

    def as_dict(self) -> dict[str, Any]:
        """Return a summary for diagnostics and the forwards sensor."""
        return {
            "type": self.kind,
            "owner": self.owner,
            "listen": f"{self.listen_host}:{self.port or self.requested_port}",
            "destination": f"{self.dest_host}:{self.dest_port}",
            "active": self.is_active,
            "since": self.opened_at.isoformat() if self.opened_at else None,
            "last_error": self.last_error,
        }
