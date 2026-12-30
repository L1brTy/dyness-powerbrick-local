"""Select platform for local Dyness PowerBrick Plus heating mode control."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DynessConfigEntry
from .const import KIND_DONGLE, SIGNAL_NEW_DEVICE, SIGNAL_STATE_UPDATE
from .heating import ALL_DAYS_MASK, HEATING_MODES
from .sensor import _build_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DynessConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Dyness heating mode selector per connected dongle."""
    runtime = entry.runtime_data
    created_dongles: set[str] = set()
    update_signal = SIGNAL_STATE_UPDATE.format(entry_id=entry.entry_id)
    new_device_signal = SIGNAL_NEW_DEVICE.format(entry_id=entry.entry_id)

    @callback
    def _ensure_select(kind: str, device_key: str, state: dict[str, Any]) -> None:
        if kind != KIND_DONGLE or device_key in created_dongles:
            return
        created_dongles.add(device_key)
        async_add_entities(
            [
                DynessHeatingModeSelect(
                    entry=entry,
                    update_signal=update_signal,
                    dongle_sn=device_key,
                    initial_state=state,
                )
            ]
        )

    for (kind, device_key), state in runtime.states.items():
        _ensure_select(kind, device_key, state)

    entry.async_on_unload(
        async_dispatcher_connect(hass, new_device_signal, _ensure_select)
    )


class DynessHeatingModeSelect(SelectEntity):
    """Selects Default, Performance, or Custom heating mode locally over MQTT."""

    _attr_has_entity_name = True
    _attr_translation_key = "heating_mode"
    _attr_options = list(HEATING_MODES)

    def __init__(
        self,
        *,
        entry: DynessConfigEntry,
        update_signal: str,
        dongle_sn: str,
        initial_state: dict[str, Any],
    ) -> None:
        self._entry = entry
        self._update_signal = update_signal
        self._dongle_sn = dongle_sn
        self._attr_unique_id = f"{entry.entry_id}_dongle_{dongle_sn}_heating_mode"
        self._attr_device_info = _build_device_info(
            KIND_DONGLE, dongle_sn, initial_state
        )
        self._state_data: dict[str, Any] = initial_state

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._update_signal, self._handle_update)
        )

    @callback
    def _handle_update(
        self, kind: str, device_key: str, state: dict[str, Any]
    ) -> None:
        if kind != KIND_DONGLE or device_key != self._dongle_sn:
            return
        self._state_data = state
        self._attr_device_info = _build_device_info(KIND_DONGLE, device_key, state)
        self.async_write_ha_state()

    @property
    def current_option(self) -> str | None:
        mode = self._state_data.get("heating_mode")
        return mode if mode in HEATING_MODES else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        keys = (
            "heating_start_time",
            "heating_end_time",
            "heating_temp_on_c",
            "heating_temp_off_c",
            "heating_weekdays_mask",
            "heating_frame_hex",
        )
        attrs = {
            k: self._state_data[k]
            for k in keys
            if k in self._state_data and self._state_data[k] is not None
        }
        return attrs or None

    async def async_select_option(self, option: str) -> None:
        start_time = str(self._state_data.get("heating_start_time") or "00:00")
        end_time = str(self._state_data.get("heating_end_time") or "23:59")
        temp_on_c = int(self._state_data.get("heating_temp_on_c") or 10)
        temp_off_c = int(self._state_data.get("heating_temp_off_c") or 15)
        weekdays_mask = int(
            self._state_data.get("heating_weekdays_mask") or ALL_DAYS_MASK
        )
        if option == "custom":
            temp_on_c = min(max(temp_on_c, 10), 20)
            temp_off_c = min(max(temp_off_c, temp_on_c + 5, 15), 25)
        ok = await self._entry.runtime_data.server.async_set_heating(
            self._dongle_sn,
            option,
            start_time=start_time,
            end_time=end_time,
            temp_on_c=temp_on_c,
            temp_off_c=temp_off_c,
            weekdays_mask=weekdays_mask,
        )
        if not ok:
            raise HomeAssistantError(
                f"Dongle {self._dongle_sn} is not currently connected"
            )
