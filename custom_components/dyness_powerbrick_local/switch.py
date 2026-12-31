"""Switch platform for toggling individual Dyness PowerBrick Plus heating slots."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DynessConfigEntry
from .const import KIND_DONGLE, SIGNAL_NEW_DEVICE, SIGNAL_STATE_UPDATE
from .sensor import _build_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DynessConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one enable/disable switch per Time-of-Use heating slot (1..4)."""
    runtime = entry.runtime_data
    created_dongles: set[str] = set()
    update_signal = SIGNAL_STATE_UPDATE.format(entry_id=entry.entry_id)
    new_device_signal = SIGNAL_NEW_DEVICE.format(entry_id=entry.entry_id)

    @callback
    def _ensure_switches(kind: str, device_key: str, state: dict[str, Any]) -> None:
        if kind != KIND_DONGLE or device_key in created_dongles:
            return
        created_dongles.add(device_key)
        async_add_entities(
            [
                DynessHeatingSlotSwitch(
                    entry=entry,
                    update_signal=update_signal,
                    dongle_sn=device_key,
                    slot_number=slot_num,
                    initial_state=state,
                )
                for slot_num in range(1, 5)
            ]
        )

    for (kind, device_key), state in runtime.states.items():
        _ensure_switches(kind, device_key, state)

    entry.async_on_unload(
        async_dispatcher_connect(hass, new_device_signal, _ensure_switches)
    )


class DynessHeatingSlotSwitch(SwitchEntity):
    """Toggles one of the 4 Time-of-Use heating periods (0x010D)."""

    _attr_has_entity_name = True

    def __init__(
        self,
        *,
        entry: DynessConfigEntry,
        update_signal: str,
        dongle_sn: str,
        slot_number: int,
        initial_state: dict[str, Any],
    ) -> None:
        self._entry = entry
        self._update_signal = update_signal
        self._dongle_sn = dongle_sn
        self._slot_number = slot_number
        self._attr_translation_key = f"heating_slot_{slot_number}_enabled"
        self._attr_unique_id = (
            f"{entry.entry_id}_dongle_{dongle_sn}_heating_slot_{slot_number}_enabled"
        )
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
    def is_on(self) -> bool | None:
        val = self._state_data.get(f"heating_slot_{self._slot_number}_enabled")
        return None if val is None else bool(val)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self._state_data.get(f"heating_slot_{self._slot_number}_data")
        return dict(data) if isinstance(data, dict) else None

    async def _set_enabled(self, enabled: bool) -> None:
        try:
            ok = await self._entry.runtime_data.server.async_set_heating_slot(
                self._dongle_sn,
                self._slot_number - 1,
                enabled=enabled,
            )
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        if not ok:
            raise HomeAssistantError(
                f"Dongle {self._dongle_sn} is not currently connected"
            )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_enabled(False)
