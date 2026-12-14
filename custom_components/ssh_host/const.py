"""Constants for the SSH Host integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "ssh_host"

CONF_KEY_PATH: Final = "key_path"
CONF_PRIVATE_KEY: Final = "private_key"
CONF_PASSPHRASE: Final = "passphrase"
CONF_KNOWN_HOSTS: Final = "known_hosts"
CONF_VERIFY_HOST_KEY: Final = "verify_host_key"
CONF_JUMP_HOST: Final = "jump_host"
CONF_CONNECT_TIMEOUT: Final = "connect_timeout"
CONF_KEEPALIVE: Final = "keepalive"

DEFAULT_PORT: Final = 22
DEFAULT_USERNAME: Final = "root"
DEFAULT_KEY_PATH: Final = "/config/.ssh/id_ed25519"
DEFAULT_CONNECT_TIMEOUT: Final = 15
DEFAULT_KEEPALIVE: Final = 30
DEFAULT_COMMAND_TIMEOUT: Final = 60
DEFAULT_SCAN_INTERVAL: Final = timedelta(minutes=5)

# Health check command; ``true`` exists on every POSIX shell, including BusyBox.
HEALTH_COMMAND: Final = "true"

SERVICE_EXECUTE: Final = "execute"
ATTR_DEVICE_ID: Final = "device_id"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_COMMAND: Final = "command"
ATTR_STDIN: Final = "stdin"
ATTR_TIMEOUT: Final = "timeout"
ATTR_CHECK: Final = "check"
