"""Constants for the Dyness PowerBrick Local integration."""

from __future__ import annotations

DOMAIN = "dyness_powerbrick_local"
NAME = "Dyness PowerBrick Local"

CONF_LISTEN_HOST = "listen_host"
CONF_LISTEN_PORT = "listen_port"
CONF_PROXY_MODE = "proxy_mode"
CONF_CLOUD_FILTER_MODE = "cloud_filter_mode"
CONF_CLOUD_ALLOW_TOPIC_PREFIXES = "cloud_allow_topic_prefixes"
CONF_UPSTREAM_HOSTS = "upstream_hosts"
CONF_UPSTREAM_PORT = "upstream_port"
CONF_STRICT_CHECKSUM = "strict_checksum"
CONF_NOMINAL_PACK_VOLTAGE = "nominal_pack_voltage"

PROXY_MODE_TEE = "tee"
PROXY_MODE_OFFLINE = "offline"

FILTER_MODE_LOG = "log"
FILTER_MODE_ALLOWLIST = "allowlist"

DEFAULT_LISTEN_HOST = "0.0.0.0"
# Port 1885 avoids colliding with Home Assistant's Mosquitto add-on (1883/1884).
DEFAULT_LISTEN_PORT = 1885
DEFAULT_PROXY_MODE = PROXY_MODE_TEE
DEFAULT_CLOUD_FILTER_MODE = FILTER_MODE_LOG
DEFAULT_CLOUD_ALLOW_TOPIC_PREFIXES = ""
# Public DNS records for euiot.dyness.com (pinned to prevent DNS rewrite loops).
DEFAULT_UPSTREAM_HOSTS = "8.211.25.186,47.254.174.207"
DEFAULT_UPSTREAM_PORT = 1883
DEFAULT_STRICT_CHECKSUM = False
DEFAULT_NOMINAL_PACK_VOLTAGE = 51.2

UPSTREAM_CONNECT_TIMEOUT = 5.0

SIGNAL_STATE_UPDATE = f"{DOMAIN}_state_update_{{entry_id}}"
SIGNAL_NEW_DEVICE = f"{DOMAIN}_new_device_{{entry_id}}"

KIND_BATTERY = "battery"
KIND_SYSTEM = "system"
KIND_DONGLE = "dongle"
KIND_PROXY = "proxy"

SERVICE_SET_HEATING = "set_heating"
SERVICE_READ_REGISTER = "read_register"
SERVICE_TEST_ACQ_CYCLE = "test_acq_cycle"
