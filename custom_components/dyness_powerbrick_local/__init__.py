"""The Dyness PowerBrick Local integration."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import (
    CONF_CLOUD_ALLOW_TOPIC_PREFIXES,
    CONF_CLOUD_FILTER_MODE,
    CONF_LISTEN_HOST,
    CONF_LISTEN_PORT,
    CONF_NOMINAL_PACK_VOLTAGE,
    CONF_PROXY_MODE,
    CONF_STRICT_CHECKSUM,
    CONF_UPSTREAM_HOSTS,
    CONF_UPSTREAM_PORT,
    DEFAULT_CLOUD_ALLOW_TOPIC_PREFIXES,
    DEFAULT_CLOUD_FILTER_MODE,
    DEFAULT_LISTEN_HOST,
    DEFAULT_LISTEN_PORT,
    DEFAULT_NOMINAL_PACK_VOLTAGE,
    DEFAULT_PROXY_MODE,
    DEFAULT_STRICT_CHECKSUM,
    DEFAULT_UPSTREAM_HOSTS,
    DEFAULT_UPSTREAM_PORT,
    DOMAIN,
    SIGNAL_NEW_DEVICE,
    SIGNAL_STATE_UPDATE,
)
from .server import DynessMqttProxyServer, ProxyConfig

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]


@dataclass
class DynessRuntimeData:
    """Runtime storage attached to a loaded config entry."""

    server: DynessMqttProxyServer
    states: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    known_devices: set[tuple[str, str]] = field(default_factory=set)


type DynessConfigEntry = ConfigEntry[DynessRuntimeData]


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def build_proxy_config(merged: dict[str, Any]) -> ProxyConfig:
    """Build ProxyConfig from merged config entry data and options."""
    return ProxyConfig(
        listen_host=str(merged.get(CONF_LISTEN_HOST, DEFAULT_LISTEN_HOST)),
        listen_port=int(merged.get(CONF_LISTEN_PORT, DEFAULT_LISTEN_PORT)),
        proxy_mode=str(merged.get(CONF_PROXY_MODE, DEFAULT_PROXY_MODE)),
        cloud_filter_mode=str(
            merged.get(CONF_CLOUD_FILTER_MODE, DEFAULT_CLOUD_FILTER_MODE)
        ),
        cloud_allow_topic_prefixes=_split_csv(
            str(
                merged.get(
                    CONF_CLOUD_ALLOW_TOPIC_PREFIXES, DEFAULT_CLOUD_ALLOW_TOPIC_PREFIXES
                )
            )
        ),
        upstream_hosts=_split_csv(
            str(merged.get(CONF_UPSTREAM_HOSTS, DEFAULT_UPSTREAM_HOSTS))
        ),
        upstream_port=int(merged.get(CONF_UPSTREAM_PORT, DEFAULT_UPSTREAM_PORT)),
        strict_checksum=bool(
            merged.get(CONF_STRICT_CHECKSUM, DEFAULT_STRICT_CHECKSUM)
        ),
        nominal_pack_voltage=float(
            merged.get(CONF_NOMINAL_PACK_VOLTAGE, DEFAULT_NOMINAL_PACK_VOLTAGE)
        ),
    )


async def async_setup_entry(hass: HomeAssistant, entry: DynessConfigEntry) -> bool:
    """Set up Dyness PowerBrick Local from a config entry."""
    merged = {**entry.data, **entry.options}
    proxy_config = build_proxy_config(merged)

    runtime_holder: dict[str, DynessRuntimeData] = {}
    new_device_signal = SIGNAL_NEW_DEVICE.format(entry_id=entry.entry_id)
    update_signal = SIGNAL_STATE_UPDATE.format(entry_id=entry.entry_id)

    def _on_state(kind: str, device_key: str, state: dict[str, Any]) -> None:
        runtime = runtime_holder.get("data")
        if runtime is None:
            return
        composite = (kind, device_key)
        runtime.states[composite] = state
        if composite not in runtime.known_devices:
            runtime.known_devices.add(composite)
            async_dispatcher_send(hass, new_device_signal, kind, device_key, state)
        async_dispatcher_send(hass, update_signal, kind, device_key, state)

    server = DynessMqttProxyServer(proxy_config, _on_state)
    runtime = DynessRuntimeData(server=server)
    runtime_holder["data"] = runtime
    entry.runtime_data = runtime

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    try:
        await server.async_start()
    except OSError as err:
        await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
        raise ConfigEntryNotReady(
            f"Cannot bind {proxy_config.listen_host}:{proxy_config.listen_port}: {err}"
        ) from err

    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    _LOGGER.info(
        "%s started on %s:%d",
        DOMAIN,
        proxy_config.listen_host,
        server.bound_port,
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DynessConfigEntry) -> bool:
    """Unload a config entry and stop the TCP server."""
    runtime = entry.runtime_data
    await runtime.server.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_reload_entry(hass: HomeAssistant, entry: DynessConfigEntry) -> None:
    """Reload config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
