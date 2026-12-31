"""The Dyness PowerBrick Local integration."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_validation as cv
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
    SERVICE_READ_REGISTER,
    SERVICE_SET_HEATING,
    SERVICE_TEST_ACQ_CYCLE,
    SIGNAL_NEW_DEVICE,
    SIGNAL_STATE_UPDATE,
)
from .heating import ALL_DAYS_MASK, HEATING_MODES
from .server import DynessMqttProxyServer, ProxyConfig

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.BUTTON,
]

SET_HEATING_SCHEMA = vol.Schema(
    {
        vol.Required("mode"): vol.In(HEATING_MODES),
        vol.Optional("slot"): vol.All(vol.Coerce(int), vol.Range(min=1, max=4)),
        vol.Optional("enabled"): cv.boolean,
        vol.Optional("start_time"): cv.string,
        vol.Optional("end_time"): cv.string,
        vol.Optional("temp_on_c"): vol.All(
            vol.Coerce(int), vol.Range(min=10, max=20)
        ),
        vol.Optional("temp_off_c"): vol.All(
            vol.Coerce(int), vol.Range(min=15, max=25)
        ),
        vol.Optional("weekdays_mask"): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=ALL_DAYS_MASK)
        ),
        vol.Optional("dongle_sn"): cv.string,
    }
)

READ_REGISTER_SCHEMA = vol.Schema(
    {
        vol.Optional("register", default="010D"): cv.string,
        vol.Optional("dongle_sn"): cv.string,
    }
)

TEST_ACQ_CYCLE_SCHEMA = vol.Schema(
    {
        vol.Required("acq_cycle_s"): vol.All(
            vol.Coerce(int), vol.Range(min=10, max=3600)
        ),
        vol.Optional("payload_format", default="top_level"): vol.In(
            ("top_level", "top_level_int", "config", "config_int")
        ),
        vol.Optional("dongle_sn"): cv.string,
    }
)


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
    _register_services(hass)
    _LOGGER.info(
        "%s started on %s:%d",
        DOMAIN,
        proxy_config.listen_host,
        server.bound_port,
    )
    return True


def _find_target_server(
    hass: HomeAssistant, dongle_sn: str | None
) -> DynessMqttProxyServer:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if dongle_sn:
        for entry in entries:
            if dongle_sn in entry.runtime_data.server.connected_dongle_sns():
                return entry.runtime_data.server
    for entry in entries:
        if entry.runtime_data.server.connected_dongle_sns():
            return entry.runtime_data.server
    raise HomeAssistantError("No Dyness dongle is currently connected")


def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_SET_HEATING):
        return

    async def handle_set_heating(call: ServiceCall) -> None:
        dongle_sn = call.data.get("dongle_sn")
        server = _find_target_server(hass, dongle_sn)
        slot_num = call.data.get("slot")
        try:
            if slot_num is not None and call.data["mode"] == "custom":
                ok = await server.async_set_heating_slot(
                    dongle_sn,
                    int(slot_num) - 1,
                    enabled=call.data.get("enabled"),
                    start_time=call.data.get("start_time"),
                    end_time=call.data.get("end_time"),
                    temp_on_c=call.data.get("temp_on_c"),
                    temp_off_c=call.data.get("temp_off_c"),
                    weekdays_mask=call.data.get("weekdays_mask"),
                    enforce_custom_hysteresis=True,
                )
            else:
                ok = await server.async_set_heating(
                    dongle_sn,
                    call.data["mode"],
                    start_time=call.data.get("start_time", "00:00"),
                    end_time=call.data.get("end_time", "23:59"),
                    temp_on_c=call.data.get("temp_on_c", 10),
                    temp_off_c=call.data.get("temp_off_c", 15),
                    weekdays_mask=call.data.get("weekdays_mask", ALL_DAYS_MASK),
                )
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        if not ok:
            raise HomeAssistantError("Failed to deliver heating command to dongle")

    async def handle_read_register(call: ServiceCall) -> None:
        dongle_sn = call.data.get("dongle_sn")
        reg_text = str(call.data["register"]).strip().removeprefix("0x").removeprefix("0X")
        try:
            register = int(reg_text, 16)
        except ValueError as err:
            raise HomeAssistantError(f"Invalid hex register: {reg_text}") from err
        server = _find_target_server(hass, dongle_sn)
        ok = await server.async_read_register(dongle_sn, register)
        if not ok:
            raise HomeAssistantError("Failed to deliver read command to dongle")

    async def handle_test_acq_cycle(call: ServiceCall) -> None:
        dongle_sn = call.data.get("dongle_sn")
        server = _find_target_server(hass, dongle_sn)
        try:
            ok = await server.async_test_acq_cycle(
                dongle_sn,
                int(call.data["acq_cycle_s"]),
                payload_format=str(call.data["payload_format"]),
            )
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        if not ok:
            raise HomeAssistantError("Failed to deliver acqCycle test to dongle")

    hass.services.async_register(
        DOMAIN, SERVICE_SET_HEATING, handle_set_heating, schema=SET_HEATING_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_READ_REGISTER, handle_read_register, schema=READ_REGISTER_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_TEST_ACQ_CYCLE,
        handle_test_acq_cycle,
        schema=TEST_ACQ_CYCLE_SCHEMA,
    )


async def async_unload_entry(hass: HomeAssistant, entry: DynessConfigEntry) -> bool:
    """Unload a config entry and stop the TCP server."""
    runtime = entry.runtime_data
    await runtime.server.async_stop()
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    remaining = [
        e for e in hass.config_entries.async_loaded_entries(DOMAIN) if e.entry_id != entry.entry_id
    ]
    if not remaining:
        for svc in (SERVICE_SET_HEATING, SERVICE_READ_REGISTER, SERVICE_TEST_ACQ_CYCLE):
            if hass.services.has_service(DOMAIN, svc):
                hass.services.async_remove(DOMAIN, svc)
    return unloaded


async def async_reload_entry(hass: HomeAssistant, entry: DynessConfigEntry) -> None:
    """Reload config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
