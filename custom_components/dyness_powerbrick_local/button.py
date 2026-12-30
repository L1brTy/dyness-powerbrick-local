"""Button platform for safe read-only register queries on Dyness dongles."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DynessConfigEntry
from .const import KIND_DONGLE, SIGNAL_NEW_DEVICE
from .heating import REG_HEATING, REG_STATUS_010C
from .sensor import _build_device_info


@dataclass(frozen=True, kw_only=True)
class DynessReadButtonDescription(ButtonEntityDescription):
    """Read-only register poll button description."""

    register: int


DONGLE_BUTTONS: tuple[DynessReadButtonDescription, ...] = (
    DynessReadButtonDescription(
        key="read_heating_config",
        translation_key="read_heating_config",
        entity_category=EntityCategory.DIAGNOSTIC,
        register=REG_HEATING,
    ),
    DynessReadButtonDescription(
        key="read_status_010c",
        translation_key="read_status_010c",
        entity_category=EntityCategory.DIAGNOSTIC,
        register=REG_STATUS_010C,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DynessConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up read-only diagnostic poll buttons per dongle."""
    runtime = entry.runtime_data
    created_dongles: set[str] = set()
    new_device_signal = SIGNAL_NEW_DEVICE.format(entry_id=entry.entry_id)

    @callback
    def _ensure_buttons(kind: str, device_key: str, state: dict[str, Any]) -> None:
        if kind != KIND_DONGLE or device_key in created_dongles:
            return
        created_dongles.add(device_key)
        async_add_entities(
            [
                DynessReadButton(
                    entry=entry,
                    dongle_sn=device_key,
                    description=desc,
                    initial_state=state,
                )
                for desc in DONGLE_BUTTONS
            ]
        )

    for (kind, device_key), state in runtime.states.items():
        _ensure_buttons(kind, device_key, state)

    entry.async_on_unload(
        async_dispatcher_connect(hass, new_device_signal, _ensure_buttons)
    )


class DynessReadButton(ButtonEntity):
    """Triggers a safe read-only /dyness/read/<dongleSn> MQTT command."""

    _attr_has_entity_name = True
    entity_description: DynessReadButtonDescription

    def __init__(
        self,
        *,
        entry: DynessConfigEntry,
        dongle_sn: str,
        description: DynessReadButtonDescription,
        initial_state: dict[str, Any],
    ) -> None:
        self._entry = entry
        self._dongle_sn = dongle_sn
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_dongle_{dongle_sn}_{description.key}"
        self._attr_device_info = _build_device_info(
            KIND_DONGLE, dongle_sn, initial_state
        )

    async def async_press(self) -> None:
        ok = await self._entry.runtime_data.server.async_read_register(
            self._dongle_sn,
            self.entity_description.register,
        )
        if not ok:
            raise HomeAssistantError(
                f"Dongle {self._dongle_sn} is not currently connected"
            )
