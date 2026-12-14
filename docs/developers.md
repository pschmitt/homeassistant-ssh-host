# Using SSH Host from other integrations

An integration can let the user pick an SSH Host entry instead of asking for
its own host, user and key. Keep the integration's own SSH fields as a
fallback so it still works without SSH Host.

## Config flow

Add an optional config entry selector and store the chosen entry id:

```python
from homeassistant.helpers.selector import ConfigEntrySelector, ConfigEntrySelectorConfig

vol.Optional("ssh_host"): ConfigEntrySelector(
    ConfigEntrySelectorConfig(integration="ssh_host")
),
```

When the field is set, ignore the integration's own SSH fields.

## Resolving the host

Do not keep a reference to the host object: resolve it each time, so a
reconfigured or reloaded SSH Host entry is picked up.

```python
from homeassistant.config_entries import ConfigEntryState


def get_ssh_host(hass, entry_id):
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != "ssh_host":
        raise ConfigEntryError("The selected SSH host was removed")
    if entry.state is not ConfigEntryState.LOADED:
        raise ConfigEntryNotReady("The selected SSH host is not loaded yet")
    return entry.runtime_data
```

This needs no import from `ssh_host`, so the integration loads when SSH Host
is not installed. `custom_components.ssh_host.async_get_ssh_host(hass, id)`
does the same and also accepts a device id.

## Host API

`entry.runtime_data` is an `SshHost` (see
[client.py](../custom_components/ssh_host/client.py)):

| Member | |
| --- | --- |
| `await host.async_run(cmd, stdin=None, timeout=60, check=False, encoding="utf-8", tty=False)` | Returns `stdout`, `stderr`, `exit_status`, `duration`, `ok` |
| `await host.async_upload(local_path, remote_path, recurse=False, preserve=False)` | Copies to the host over SCP; raises `SshTransferError` when the host refuses |
| `await host.async_download(remote_path, local_path, recurse=False, preserve=False)` | Copies from the host over SCP |
| `await host.async_open_forward("local" \| "remote", dest_host, dest_port, listen_host=None, listen_port=0, owner="")` | Opens a managed forward (`ssh -L` or `ssh -R`) and returns an `SshForward` |
| `await forward.async_ensure()` | Reopens the forward if it is down and returns its port; call it before each use |
| `await forward.async_close()` | Closes the forward |
| `forward.port`, `forward.is_active` | The listening port (stable across reopenings) and whether it is up |
| `await host.async_forward_local_port(dest_host, dest_port)` | An unmanaged local forward: an asyncssh listener you close yourself |
| `await host.async_get_connection()` | The shared `asyncssh.SSHClientConnection`, for SFTP and the rest |
| `host.is_connected` | Whether the shared connection is open |
| `host.label` | `user@host[:port]`, for logs |

Errors derive from `HomeAssistantError`: `SshHostConnectionError`,
`SshHostAuthError`, `SshHostKeyError` (`SshHostKeyMismatchError` when the host
presents another key), `SshHostTimeoutError` and `SshCommandError` (with
`check=True`). Never close the shared connection from a consumer.

Managed forwards are listed, with their `owner`, in the host's **SSH
forwards** sensor. When the connection drops, SSH Host reconnects with backoff
and reopens them on the same ports.

Every operation counts towards the host's health: failures raise a repair
once they last longer than the repair delay, and the next success removes it.
A host marked "Not always on" (`ephemeral` option) raises no repair for being
unreachable.
A command that exits non-zero or times out still counts as a success, because
the host answered.

## Device

Show your device as connected via the SSH host, so it appears on the SSH
host's device page:

```python
DeviceInfo(
    identifiers={(DOMAIN, entry.entry_id)},
    via_device=("ssh_host", ssh_host_entry_id),
)
```

Set it only when that device exists in the device registry.
