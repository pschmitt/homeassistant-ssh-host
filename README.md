<div align="center">
  <img src="assets/logo.png" width="128" alt="SSH Host logo">

  [![Open this integration in Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=pschmitt&repository=homeassistant-ssh-host&category=integration)
</div>

<h1 align="center">SSH Host</h1>

<p align="center">
  Set up SSH hosts once in Home Assistant and let automations and other
  integrations run commands on them without their own host, user or key.
</p>

## Features

- **One device per host**: host, port, user and a private key file, a pasted
  key or a password are stored once, in a config entry.
- **Pinned host keys**: the host key is shown for you to accept on setup and
  checked on every connection after that.
- **Jump hosts**: connect through another SSH host, like `ProxyJump`.
- **Fallback hosts**: other addresses of the same machine, such as a VPN
  address, tried in order when the host fails. The pinned host key applies to
  all of them, and the address that worked last is tried first.
- **Shared connection**: one asyncssh connection per host, opened on first use
  and reopened after it drops.
- **`ssh_host.execute` action**: runs a command, optionally with standard
  input or a terminal, and returns `stdout`, `stderr` and `exit_status`. It
  targets a device, or any `user@host`: that uses the matching device if there
  is one, otherwise a one-off connection whose host key is pinned on first use
  (`ssh_host.forget_host_key` unpins it).
- **`ssh_host.upload` and `ssh_host.download` actions**: copy files or
  directories over SCP, to the same targets. Local paths must be in
  `allowlist_external_dirs`.
- **Health checks**: active (a command of your choice, `true` by default, on an
  interval) or passive (only the commands other integrations run count). A
  reachability binary sensor and a latency sensor per host.
- **Repairs that close by themselves**: unreachable host, failed login, failing
  health check and changed host key. A host key that changes during a reboot,
  for example in an initrd SSH server before disk unlock, closes the repair
  again once the pinned key is back; a key changed on purpose is pinned from
  the repair. A host marked **Not always on** (a laptop, a KVM that is often
  off) raises no repair for being unreachable.
- **Port forwards**: local (`ssh -L`) and remote (`ssh -R`) forwards that
  reopen after a reconnect, listed in an **SSH forwards** diagnostic sensor.
- **API for other integrations**: run commands or forward ports through a
  host the user picks; their devices show as connected via the SSH host. See
  [docs/developers.md](docs/developers.md).

## Install

Use the badge above, or add `https://github.com/pschmitt/homeassistant-ssh-host`
as a custom repository of type *Integration* in HACS. Restart Home Assistant,
then add **SSH Host** under *Settings > Devices & services*.

The private key file must be readable inside Home Assistant, for example
`/config/.ssh/id_ed25519`.

## Quick start

```yaml
action: ssh_host.execute
data:
  device_id: 0123456789abcdef0123456789abcdef  # the SSH host device
  command: uptime                              # any shell command
  timeout: 30                                  # seconds
response_variable: result                      # result.stdout, result.exit_status
```

Pick the device in the action editor instead of typing its id.

## Documentation

| Topic | |
| --- | --- |
| [Using SSH Host from other integrations](docs/developers.md) | Python API, config flow selector and fallback to own settings |

## Nix

The flake packages the integration for NixOS. Add it to
`services.home-assistant.customComponents`:

```nix
{
  inputs.ssh-host.url = "github:pschmitt/homeassistant-ssh-host";

  # in a NixOS module
  services.home-assistant.customComponents = [
    inputs.ssh-host.packages.${pkgs.stdenv.hostPlatform.system}.ssh_host
  ];
}
```

Or apply `inputs.ssh-host.overlays.default` and use
`pkgs.home-assistant-custom-components.ssh_host`.

## License

GPL-3.0-only. See [LICENSE](LICENSE).
