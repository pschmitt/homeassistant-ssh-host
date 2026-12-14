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
| `await host.async_run(cmd, stdin=None, timeout=60, check=False, encoding="utf-8")` | Returns `stdout`, `stderr`, `exit_status`, `duration`, `ok` |
| `await host.async_forward_local_port(dest_host, dest_port)` | Returns an asyncssh listener; `listener.get_port()` is the local port. Close it when done |
| `await host.async_get_connection()` | The shared `asyncssh.SSHClientConnection`, for SFTP and the rest |
| `host.is_connected` | Whether the shared connection is open |
| `host.label` | `user@host[:port]`, for logs |

Errors derive from `HomeAssistantError`: `SshHostConnectionError`,
`SshHostAuthError`, `SshHostKeyError`, `SshHostTimeoutError` and
`SshCommandError` (with `check=True`). Never close the shared connection from
a consumer; a forwarded port stops working when it drops, so check
`host.is_connected` and forward again.
