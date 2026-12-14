"""Constants for the SSH Host integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "ssh_host"

CONF_KEY_PATH: Final = "key_path"
CONF_PRIVATE_KEY: Final = "private_key"
CONF_PASSPHRASE: Final = "passphrase"
CONF_KNOWN_HOSTS: Final = "known_hosts"
CONF_VERIFY_HOST_KEY: Final = "verify_host_key"
CONF_JUMP_HOST: Final = "jump_host"
# Other addresses of the same machine, tried in order when the host fails.
CONF_FALLBACK_HOSTS: Final = "fallback_hosts"
CONF_CONNECT_TIMEOUT: Final = "connect_timeout"
CONF_KEEPALIVE: Final = "keepalive"

DEFAULT_PORT: Final = 22
DEFAULT_USERNAME: Final = "root"
DEFAULT_KEY_PATH: Final = "/config/.ssh/id_ed25519"
DEFAULT_CONNECT_TIMEOUT: Final = 15
DEFAULT_KEEPALIVE: Final = 30
DEFAULT_COMMAND_TIMEOUT: Final = 60
# Options. Active: run the health check command on an interval. Passive: only
# the commands other integrations and automations run tell whether a host works.
CONF_HEALTH_CHECK_MODE: Final = "health_check_mode"
CONF_HEALTH_CHECK_INTERVAL: Final = "health_check_interval"
CONF_HEALTH_CHECK_COMMAND: Final = "health_check_command"
CONF_REPAIR_DELAY: Final = "repair_delay"
# The host is not always on: being unreachable raises no repair.
CONF_EPHEMERAL: Final = "ephemeral"
HEALTH_CHECK_ACTIVE: Final = "active"
HEALTH_CHECK_PASSIVE: Final = "passive"
DEFAULT_HEALTH_CHECK_MODE: Final = HEALTH_CHECK_ACTIVE
DEFAULT_HEALTH_CHECK_INTERVAL: Final = 5  # minutes
# ``true`` exists on every POSIX shell, including BusyBox.
DEFAULT_HEALTH_CHECK_COMMAND: Final = "true"
DEFAULT_REPAIR_DELAY: Final = 10  # minutes a failure must last before a repair
HEALTH_CHECK_TIMEOUT: Final = 30

ISSUE_UNREACHABLE: Final = "unreachable"
ISSUE_AUTH_FAILED: Final = "auth_failed"
ISSUE_HOST_KEY_CHANGED: Final = "host_key_changed"
ISSUE_HEALTH_CHECK_FAILED: Final = "health_check_failed"
ISSUES: Final = (
    ISSUE_UNREACHABLE,
    ISSUE_AUTH_FAILED,
    ISSUE_HOST_KEY_CHANGED,
    ISSUE_HEALTH_CHECK_FAILED,
)

SERVICE_EXECUTE: Final = "execute"
SERVICE_FORGET_HOST_KEY: Final = "forget_host_key"
SERVICE_UPLOAD: Final = "upload"
SERVICE_DOWNLOAD: Final = "download"
ATTR_LOCAL_PATH: Final = "local_path"
ATTR_REMOTE_PATH: Final = "remote_path"
ATTR_RECURSIVE: Final = "recursive"
ATTR_PRESERVE: Final = "preserve"
DEFAULT_TRANSFER_TIMEOUT: Final = 600
ATTR_HOST: Final = "host"
ATTR_USERNAME: Final = "username"
ATTR_PORT: Final = "port"
ATTR_KEY_PATH: Final = "key_path"
ATTR_FALLBACK_HOSTS: Final = "fallback_hosts"
ATTR_TTY: Final = "tty"
ATTR_DEVICE_ID: Final = "device_id"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_COMMAND: Final = "command"
ATTR_STDIN: Final = "stdin"
ATTR_TIMEOUT: Final = "timeout"
ATTR_CHECK: Final = "check"
