"""Sensor platform for Dyness PowerBrick Local."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DynessConfigEntry
from .const import (
    DOMAIN,
    KIND_BATTERY,
    KIND_DONGLE,
    KIND_PROXY,
    KIND_SYSTEM,
    SIGNAL_NEW_DEVICE,
    SIGNAL_STATE_UPDATE,
)


@dataclass(frozen=True, kw_only=True)
class DynessSensorDescription(SensorEntityDescription):
    """Describes a Dyness PowerBrick Local sensor."""

    extra_attr_keys: tuple[str, ...] = ()
    extra_attrs_dict_key: str | None = None


BATTERY_SENSORS: tuple[DynessSensorDescription, ...] = (
    DynessSensorDescription(
        key="soc_pct",
        translation_key="soc_pct",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    DynessSensorDescription(
        key="power_w",
        translation_key="power_w",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    DynessSensorDescription(
        key="current_a",
        translation_key="current_a",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
    ),
    DynessSensorDescription(
        key="voltage_v",
        translation_key="voltage_v",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=3,
    ),
    DynessSensorDescription(
        key="battery_status",
        translation_key="battery_status",
    ),
    DynessSensorDescription(
        key="cycles",
        translation_key="cycles",
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    DynessSensorDescription(
        key="remaining_ah",
        translation_key="remaining_ah",
        native_unit_of_measurement="Ah",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
    ),
    DynessSensorDescription(
        key="total_ah",
        translation_key="total_ah",
        native_unit_of_measurement="Ah",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="remaining_kwh",
        translation_key="remaining_kwh",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
    ),
    DynessSensorDescription(
        key="usable_kwh",
        translation_key="usable_kwh",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="cell_min_v",
        translation_key="cell_min_v",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=3,
    ),
    DynessSensorDescription(
        key="cell_max_v",
        translation_key="cell_max_v",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=3,
    ),
    DynessSensorDescription(
        key="cell_diff_mv",
        translation_key="cell_diff_mv",
        native_unit_of_measurement="mV",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    ),
    DynessSensorDescription(
        key="temp_bms_pcb_c",
        translation_key="temp_bms_pcb_c",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    DynessSensorDescription(
        key="temp_cell_min_c",
        translation_key="temp_cell_min_c",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    DynessSensorDescription(
        key="temp_cell_max_c",
        translation_key="temp_cell_max_c",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    DynessSensorDescription(
        key="alarm_status",
        translation_key="alarm_status",
        entity_category=EntityCategory.DIAGNOSTIC,
        extra_attr_keys=("alarm_raw", "status_flags_hex"),
    ),
    DynessSensorDescription(
        key="status_flags_hex",
        translation_key="status_flags_hex",
        entity_category=EntityCategory.DIAGNOSTIC,
        extra_attr_keys=("status_bit_charge", "status_bit_discharge", "status_bit_heating"),
    ),
    DynessSensorDescription(
        key="firmware_version",
        translation_key="firmware_version",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="module_sn",
        translation_key="module_sn",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="role",
        translation_key="role",
        entity_category=EntityCategory.DIAGNOSTIC,
        extra_attr_keys=("adr",),
    ),
)

SYSTEM_SENSORS: tuple[DynessSensorDescription, ...] = (
    DynessSensorDescription(
        key="system_soc_pct",
        translation_key="system_soc_pct",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    ),
    DynessSensorDescription(
        key="system_soh_pct",
        translation_key="system_soh_pct",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    ),
    DynessSensorDescription(
        key="system_voltage_v",
        translation_key="system_voltage_v",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
    ),
    DynessSensorDescription(
        key="system_current_a",
        translation_key="system_current_a",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    DynessSensorDescription(
        key="system_power_w",
        translation_key="system_power_w",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    DynessSensorDescription(
        key="module_count",
        translation_key="module_count",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    DynessSensorDescription(
        key="cell_max_v",
        translation_key="system_cell_max_v",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=3,
        extra_attr_keys=("cell_max_module", "cell_max_index"),
    ),
    DynessSensorDescription(
        key="cell_min_v",
        translation_key="system_cell_min_v",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=3,
        extra_attr_keys=("cell_min_module", "cell_min_index"),
    ),
    DynessSensorDescription(
        key="temp_cell_max_c",
        translation_key="system_temp_cell_max_c",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    DynessSensorDescription(
        key="temp_cell_min_c",
        translation_key="system_temp_cell_min_c",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    DynessSensorDescription(
        key="temp_cell_avg_c",
        translation_key="system_temp_cell_avg_c",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    DynessSensorDescription(
        key="temp_bms_max_c",
        translation_key="system_temp_bms_max_c",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    DynessSensorDescription(
        key="temp_bms_min_c",
        translation_key="system_temp_bms_min_c",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    DynessSensorDescription(
        key="charge_voltage_limit_v",
        translation_key="charge_voltage_limit_v",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="discharge_voltage_limit_v",
        translation_key="discharge_voltage_limit_v",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="charge_current_limit_a",
        translation_key="charge_current_limit_a",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        extra_attr_keys=("charge_enabled", "limit_flags_hex"),
    ),
    DynessSensorDescription(
        key="discharge_current_limit_a",
        translation_key="discharge_current_limit_a",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        extra_attr_keys=("discharge_enabled", "limit_flags_hex"),
    ),
)

DONGLE_SENSORS: tuple[DynessSensorDescription, ...] = (
    DynessSensorDescription(
        key="acq_cycle_s",
        translation_key="acq_cycle_s",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="wifi_strength",
        translation_key="wifi_strength",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="wifi_ip",
        translation_key="wifi_ip",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="wifi_ssid",
        translation_key="wifi_ssid",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="heating_slot_1",
        translation_key="heating_slot_1",
        extra_attrs_dict_key="heating_slot_1_data",
    ),
    DynessSensorDescription(
        key="heating_slot_2",
        translation_key="heating_slot_2",
        extra_attrs_dict_key="heating_slot_2_data",
    ),
    DynessSensorDescription(
        key="heating_slot_3",
        translation_key="heating_slot_3",
        extra_attrs_dict_key="heating_slot_3_data",
    ),
    DynessSensorDescription(
        key="heating_slot_4",
        translation_key="heating_slot_4",
        extra_attrs_dict_key="heating_slot_4_data",
    ),
)

PROXY_SENSORS: tuple[DynessSensorDescription, ...] = (
    DynessSensorDescription(
        key="connected_clients",
        translation_key="connected_clients",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        extra_attr_keys=("proxy_mode", "cloud_filter_mode", "listen_port"),
    ),
    DynessSensorDescription(
        key="packets_received",
        translation_key="packets_received",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="blocked_cloud_packets",
        translation_key="blocked_cloud_packets",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="last_packet_time",
        translation_key="last_packet_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    DynessSensorDescription(
        key="last_cloud_tx",
        translation_key="last_cloud_tx",
        entity_category=EntityCategory.DIAGNOSTIC,
        extra_attr_keys=("last_cloud_tx_payload",),
    ),
    DynessSensorDescription(
        key="last_blocked_cloud_tx",
        translation_key="last_blocked_cloud_tx",
        entity_category=EntityCategory.DIAGNOSTIC,
        extra_attr_keys=("last_blocked_cloud_tx_payload",),
    ),
    DynessSensorDescription(
        key="last_battery_reply",
        translation_key="last_battery_reply",
        entity_category=EntityCategory.DIAGNOSTIC,
        extra_attr_keys=("last_battery_reply_payload",),
    ),
)


def _battery_dynamic_descriptions(
    state: dict[str, Any],
) -> list[DynessSensorDescription]:
    descs = list(BATTERY_SENSORS)
    cell_count = int(state.get("cell_count", 0))
    for i in range(1, cell_count + 1):
        key = f"cell_{i:02d}_v"
        if key in state:
            descs.append(
                DynessSensorDescription(
                    key=key,
                    translation_key=key,
                    native_unit_of_measurement=UnitOfElectricPotential.VOLT,
                    device_class=SensorDeviceClass.VOLTAGE,
                    state_class=SensorStateClass.MEASUREMENT,
                    suggested_display_precision=3,
                    entity_category=EntityCategory.DIAGNOSTIC,
                )
            )
    for i in range(1, 9):
        key = f"temp_cell_{i}_c"
        if key in state:
            descs.append(
                DynessSensorDescription(
                    key=key,
                    translation_key=key,
                    native_unit_of_measurement=UnitOfTemperature.CELSIUS,
                    device_class=SensorDeviceClass.TEMPERATURE,
                    state_class=SensorStateClass.MEASUREMENT,
                    suggested_display_precision=1,
                    entity_category=EntityCategory.DIAGNOSTIC,
                )
            )
    return descs


def _build_device_info(kind: str, key: str, state: dict[str, Any]) -> DeviceInfo:
    if kind == KIND_BATTERY:
        role = state.get("role", "Battery")
        return DeviceInfo(
            identifiers={(DOMAIN, f"battery_{key}")},
            name=f"Dyness PowerBrick Plus {role} ({key[-4:]})",
            manufacturer="Dyness",
            model="PowerBrick Plus (DAG-ZH-LV-3.3)",
            serial_number=key,
            sw_version=state.get("firmware_version"),
        )
    if kind == KIND_SYSTEM:
        return DeviceInfo(
            identifiers={(DOMAIN, f"system_{key}")},
            name=f"Dyness System ({key})",
            manufacturer="Dyness",
            model="PowerBrick Plus System",
        )
    if kind == KIND_DONGLE:
        return DeviceInfo(
            identifiers={(DOMAIN, f"dongle_{key}")},
            name=f"Dyness WiFi Dongle ({key})",
            manufacturer=state.get("manufacturer") or "Dyness",
            model=state.get("model") or "DAG-ZH-LV-3.3",
            serial_number=key,
            sw_version=state.get("firmware_version"),
            hw_version=state.get("hardware_version"),
        )
    port = state.get("listen_port", key)
    return DeviceInfo(
        identifiers={(DOMAIN, f"proxy_{key}")},
        name=f"Dyness Local Proxy (:{port})",
        manufacturer="Dyness PowerBrick Local",
        model="MQTT 3.1.1 Tee/Filter Proxy",
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DynessConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Dyness PowerBrick Local sensors dynamically."""
    runtime = entry.runtime_data
    created_entities: set[tuple[str, str, str]] = set()
    update_signal = SIGNAL_STATE_UPDATE.format(entry_id=entry.entry_id)
    new_device_signal = SIGNAL_NEW_DEVICE.format(entry_id=entry.entry_id)

    @callback
    def _ensure_entities(kind: str, device_key: str, state: dict[str, Any]) -> None:
        if kind == KIND_BATTERY:
            descriptions: list[DynessSensorDescription] = _battery_dynamic_descriptions(
                state
            )
        elif kind == KIND_SYSTEM:
            descriptions = list(SYSTEM_SENSORS)
        elif kind == KIND_DONGLE:
            descriptions = list(DONGLE_SENSORS)
        elif kind == KIND_PROXY:
            descriptions = list(PROXY_SENSORS)
        else:
            return

        new_entities: list[DynessLocalSensor] = []
        for desc in descriptions:
            ent_key = (kind, device_key, desc.key)
            if ent_key in created_entities:
                continue
            created_entities.add(ent_key)
            new_entities.append(
                DynessLocalSensor(
                    entry_id=entry.entry_id,
                    update_signal=update_signal,
                    kind=kind,
                    device_key=device_key,
                    description=desc,
                    initial_state=state,
                )
            )
        if new_entities:
            async_add_entities(new_entities)

    for (kind, device_key), state in runtime.states.items():
        _ensure_entities(kind, device_key, state)

    entry.async_on_unload(
        async_dispatcher_connect(hass, new_device_signal, _ensure_entities)
    )
    entry.async_on_unload(
        async_dispatcher_connect(hass, update_signal, _ensure_entities)
    )


class DynessLocalSensor(SensorEntity):
    """Represents one decoded metric pushed by a Dyness dongle."""

    _attr_has_entity_name = True
    entity_description: DynessSensorDescription

    def __init__(
        self,
        *,
        entry_id: str,
        update_signal: str,
        kind: str,
        device_key: str,
        description: DynessSensorDescription,
        initial_state: dict[str, Any],
    ) -> None:
        self._update_signal = update_signal
        self._kind = kind
        self._device_key = device_key
        self.entity_description = description
        self._attr_unique_id = f"{entry_id}_{kind}_{device_key}_{description.key}"
        self._attr_device_info = _build_device_info(kind, device_key, initial_state)
        self._state_data: dict[str, Any] = initial_state

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._update_signal, self._handle_update)
        )

    @callback
    def _handle_update(
        self, kind: str, device_key: str, state: dict[str, Any]
    ) -> None:
        if kind != self._kind or device_key != self._device_key:
            return
        self._state_data = state
        self._attr_device_info = _build_device_info(kind, device_key, state)
        self.async_write_ha_state()

    @property
    def native_value(self) -> Any:
        return self._state_data.get(self.entity_description.key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.extra_attrs_dict_key:
            nested = self._state_data.get(self.entity_description.extra_attrs_dict_key)
            if isinstance(nested, dict):
                return dict(nested)
        if not self.entity_description.extra_attr_keys:
            return None
        attrs = {
            key: self._state_data[key]
            for key in self.entity_description.extra_attr_keys
            if key in self._state_data and self._state_data[key] is not None
        }
        return attrs or None
