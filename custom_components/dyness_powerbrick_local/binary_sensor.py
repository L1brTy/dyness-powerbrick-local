"""Binary sensor platform for Dyness PowerBrick Local."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DynessConfigEntry
from .const import KIND_BATTERY, SIGNAL_NEW_DEVICE, SIGNAL_STATE_UPDATE
from .sensor import _build_device_info


@dataclass(frozen=True, kw_only=True)
class DynessBinarySensorDescription(BinarySensorEntityDescription):
    """Describes a Dyness PowerBrick Local binary sensor."""

    extra_attr_keys: tuple[str, ...] = ()


BATTERY_BINARY_SENSORS: tuple[DynessBinarySensorDescription, ...] = (
    DynessBinarySensorDescription(
        key="heating_active",
        translation_key="heating_active",
        device_class=BinarySensorDeviceClass.HEAT,
        extra_attr_keys=(
            "status_flags_hex",
            "status_bit_heating",
            "status_bit_discharge",
            "status_bit_charge",
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DynessConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Dyness PowerBrick Local binary sensors dynamically."""
    runtime = entry.runtime_data
    created_entities: set[tuple[str, str, str]] = set()
    update_signal = SIGNAL_STATE_UPDATE.format(entry_id=entry.entry_id)
    new_device_signal = SIGNAL_NEW_DEVICE.format(entry_id=entry.entry_id)

    @callback
    def _ensure_entities(kind: str, device_key: str, state: dict[str, Any]) -> None:
        if kind != KIND_BATTERY:
            return
        new_entities: list[DynessLocalBinarySensor] = []
        for desc in BATTERY_BINARY_SENSORS:
            if desc.key not in state:
                continue
            ent_key = (kind, device_key, desc.key)
            if ent_key in created_entities:
                continue
            created_entities.add(ent_key)
            new_entities.append(
                DynessLocalBinarySensor(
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


class DynessLocalBinarySensor(BinarySensorEntity):
    """Represents one binary flag decoded from a Dyness battery frame."""

    _attr_has_entity_name = True
    entity_description: DynessBinarySensorDescription

    def __init__(
        self,
        *,
        entry_id: str,
        update_signal: str,
        kind: str,
        device_key: str,
        description: DynessBinarySensorDescription,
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
    def is_on(self) -> bool | None:
        val = self._state_data.get(self.entity_description.key)
        return None if val is None else bool(val)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if not self.entity_description.extra_attr_keys:
            return None
        attrs = {
            key: self._state_data[key]
            for key in self.entity_description.extra_attr_keys
            if key in self._state_data and self._state_data[key] is not None
        }
        return attrs or None
