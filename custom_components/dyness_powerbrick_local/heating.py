"""Dyness PowerBrick Plus heating control & register read/write codec (A00A...D00D)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

HEADER = bytes([0xA0, 0x0A])
TRAILER = bytes([0xD0, 0x0D])

REG_STATUS_010C = 0x010C
REG_HEATING = 0x010D

OP_READ = 0x01
OP_WRITE = 0x02

SLOT_DISABLED = 0x55
SLOT_ENABLED = 0xAA

HEATING_MODE_DEFAULT = "default"
HEATING_MODE_PERFORMANCE = "performance"
HEATING_MODE_CUSTOM = "custom"
HEATING_MODES = (
    HEATING_MODE_DEFAULT,
    HEATING_MODE_PERFORMANCE,
    HEATING_MODE_CUSTOM,
)

ALL_DAYS_MASK = 0x7F


def crc16_xmodem(data: bytes) -> int:
    """Compute CRC-16/XMODEM (poly=0x1021, init=0x0000, big-endian)."""
    crc = 0x0000
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def _wrap_frame(register: int, op: int, payload: bytes) -> str:
    body = (
        HEADER
        + register.to_bytes(2, "big")
        + bytes([op])
        + len(payload).to_bytes(2, "big")
        + payload
    )
    crc = crc16_xmodem(body).to_bytes(2, "big")
    return (body + crc + TRAILER).hex().upper()


def parse_hhmm(value: str) -> tuple[int, int]:
    """Parse an HH:MM string into validated (hour, minute)."""
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid time format '{value}', expected HH:MM")
    hour = int(parts[0])
    minute = int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Time out of range '{value}', expected 00:00..23:59")
    return hour, minute


@dataclass(frozen=True)
class HeatingSlot:
    """One of the 4 heating schedule periods in register 0x010D."""

    index: int
    enabled: bool
    weekdays_mask: int
    start_h: int
    start_m: int
    end_h: int
    end_m: int
    temp_on_c: int
    temp_off_c: int

    def validate(self) -> None:
        if not (0 <= self.index <= 3):
            raise ValueError(f"Slot index {self.index} must be 0..3")
        if not (0 <= self.weekdays_mask <= ALL_DAYS_MASK):
            raise ValueError(f"Weekdays mask {self.weekdays_mask} must be 0..127")
        if not (0 <= self.start_h <= 23 and 0 <= self.start_m <= 59):
            raise ValueError("Start time must be 00:00..23:59")
        if not (0 <= self.end_h <= 23 and 0 <= self.end_m <= 59):
            raise ValueError("End time must be 00:00..23:59")
        if self.enabled:
            if not (10 <= self.temp_on_c <= 20):
                raise ValueError(
                    f"Turn-on temperature {self.temp_on_c} C must be 10..20 C"
                )
            if not (15 <= self.temp_off_c <= 25):
                raise ValueError(
                    f"Turn-off temperature {self.temp_off_c} C must be 15..25 C"
                )
            if self.temp_off_c - self.temp_on_c < 4:
                raise ValueError(
                    "Turn-off temperature must be at least 4 C above turn-on temperature"
                )

    def to_bytes(self) -> bytes:
        self.validate()
        return bytes(
            [
                self.index,
                SLOT_ENABLED if self.enabled else SLOT_DISABLED,
                self.weekdays_mask,
                self.start_h,
                self.start_m,
                self.end_h,
                self.end_m,
                self.temp_on_c,
                self.temp_off_c,
            ]
        )


def build_read_frame(register: int) -> str:
    """Build an 11-byte A00A read command frame for a 16-bit register."""
    if not (0 <= register <= 0xFFFF):
        raise ValueError(f"Register out of range: {register}")
    return _wrap_frame(register, OP_READ, b"")


def build_heating_write_frame(slots: list[HeatingSlot]) -> str:
    """Build the 48-byte A00A010D write frame for 4 heating schedule slots."""
    if len(slots) != 4:
        raise ValueError(f"Expected 4 heating slots, got {len(slots)}")
    payload = bytearray([4])
    for slot in slots:
        payload.extend(slot.to_bytes())
    return _wrap_frame(REG_HEATING, OP_WRITE, bytes(payload))


def build_heating_preset_slots(
    mode: str,
    *,
    start_time: str = "00:00",
    end_time: str = "23:59",
    temp_on_c: int = 10,
    temp_off_c: int = 15,
    weekdays_mask: int = ALL_DAYS_MASK,
) -> list[HeatingSlot]:
    """Construct the 4 slots matching the official Dyness heating modes."""
    if mode == HEATING_MODE_DEFAULT:
        return [
            HeatingSlot(
                index=i,
                enabled=False,
                weekdays_mask=ALL_DAYS_MASK,
                start_h=0,
                start_m=0,
                end_h=23,
                end_m=59,
                temp_on_c=15,
                temp_off_c=20,
            )
            for i in range(4)
        ]

    if mode == HEATING_MODE_PERFORMANCE:
        return [
            HeatingSlot(
                index=i,
                enabled=(i == 0),
                weekdays_mask=ALL_DAYS_MASK,
                start_h=0,
                start_m=0,
                end_h=23,
                end_m=59,
                temp_on_c=18,
                temp_off_c=22,
            )
            for i in range(4)
        ]

    if mode == HEATING_MODE_CUSTOM:
        sh, sm = parse_hhmm(start_time)
        eh, em = parse_hhmm(end_time)
        slot0 = HeatingSlot(
            index=0,
            enabled=True,
            weekdays_mask=weekdays_mask,
            start_h=sh,
            start_m=sm,
            end_h=eh,
            end_m=em,
            temp_on_c=int(temp_on_c),
            temp_off_c=int(temp_off_c),
        )
        slot0.validate()
        if slot0.temp_off_c - slot0.temp_on_c < 5:
            raise ValueError(
                "Custom mode requires at least 5 C hysteresis between turn-on and turn-off temperature"
            )
        inactive = [
            HeatingSlot(
                index=i,
                enabled=False,
                weekdays_mask=ALL_DAYS_MASK,
                start_h=0,
                start_m=0,
                end_h=0,
                end_m=0,
                temp_on_c=10,
                temp_off_c=15,
            )
            for i in range(1, 4)
        ]
        return [slot0, *inactive]

    raise ValueError(f"Unsupported heating mode: {mode}")


def format_weekdays_mask(mask: int) -> str:
    """Format a 7-bit weekday mask without assuming unverified bit ordering."""
    if mask == ALL_DAYS_MASK:
        return "Mon-Sun"
    if mask == 0:
        return "None"
    return f"0x{mask:02x} ({mask:07b})"


def format_slot_summary(slot: dict[str, Any]) -> str:
    """Format a concise single-line summary for a heating schedule sensor."""
    state = "ON" if slot["enabled"] else "OFF"
    days = format_weekdays_mask(int(slot["weekdays_mask"]))
    return (
        f"{state} · {slot['start_time']}–{slot['end_time']} · "
        f"{slot['temp_on_c']}→{slot['temp_off_c']} °C · {days}"
    )


def build_heating_slot_update(
    current_slots: list[dict[str, Any]],
    slot_index: int,
    *,
    enabled: bool | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
    temp_on_c: int | None = None,
    temp_off_c: int | None = None,
    weekdays_mask: int | None = None,
    enforce_custom_hysteresis: bool = False,
) -> list[HeatingSlot]:
    """Update a single heating slot (0..3) while preserving the other 3 slots."""
    if not (0 <= slot_index <= 3):
        raise ValueError(f"Slot index {slot_index} must be 0..3")
    if len(current_slots) != 4:
        raise ValueError("Current 4 heating slots must be read (0x010D) before editing one slot")

    updated: list[HeatingSlot] = []
    for i, existing in enumerate(current_slots):
        is_target = i == slot_index
        en = bool(enabled) if (is_target and enabled is not None) else bool(existing["enabled"])
        st = start_time if (is_target and start_time is not None) else str(existing["start_time"])
        et = end_time if (is_target and end_time is not None) else str(existing["end_time"])
        t_on = int(temp_on_c) if (is_target and temp_on_c is not None) else int(existing["temp_on_c"])
        t_off = int(temp_off_c) if (is_target and temp_off_c is not None) else int(existing["temp_off_c"])
        mask = int(weekdays_mask) if (is_target and weekdays_mask is not None) else int(existing["weekdays_mask"])
        sh, sm = parse_hhmm(st)
        eh, em = parse_hhmm(et)
        slot = HeatingSlot(
            index=i,
            enabled=en,
            weekdays_mask=mask,
            start_h=sh,
            start_m=sm,
            end_h=eh,
            end_m=em,
            temp_on_c=t_on,
            temp_off_c=t_off,
        )
        slot.validate()
        if is_target and enforce_custom_hysteresis and slot.enabled and (slot.temp_off_c - slot.temp_on_c < 5):
            raise ValueError(
                "Custom mode requires at least 5 C hysteresis between turn-on and turn-off temperature"
            )
        updated.append(slot)
    return updated


def decode_heating_frame(hex_str: str) -> dict[str, Any] | None:
    """Decode an A00A010D heating write/reply frame into normalized HA state."""
    clean = hex_str.strip().replace(" ", "")
    if not clean or len(clean) % 2 != 0:
        return None
    try:
        raw = bytes.fromhex(clean)
    except ValueError:
        return None

    if len(raw) < 12 or raw[:2] != HEADER or raw[-2:] != TRAILER:
        return None
    reg = int.from_bytes(raw[2:4], "big")
    if reg != REG_HEATING:
        return None
    crc_given = int.from_bytes(raw[-4:-2], "big")
    crc_calc = crc16_xmodem(raw[:-4])
    if crc_given != crc_calc:
        return None

    op = raw[4]
    payload_len = int.from_bytes(raw[5:7], "big")
    payload = raw[7 : 7 + payload_len]

    slots: list[dict[str, Any]] = []
    if op == OP_WRITE and len(payload) >= 1 + 4 * 9 and payload[0] == 4:
        for i in range(4):
            chunk = payload[1 + i * 9 : 1 + (i + 1) * 9]
            slots.append(
                {
                    "index": chunk[0],
                    "enabled": chunk[1] == SLOT_ENABLED,
                    "weekdays_mask": chunk[2],
                    "start_time": f"{chunk[3]:02d}:{chunk[4]:02d}",
                    "end_time": f"{chunk[5]:02d}:{chunk[6]:02d}",
                    "temp_on_c": chunk[7],
                    "temp_off_c": chunk[8],
                }
            )
    elif op == 0x03 and len(payload) >= 4 * 8:
        # Read-reply frames omit the slot-count byte and per-slot index bytes.
        for i in range(4):
            chunk = payload[i * 8 : (i + 1) * 8]
            slots.append(
                {
                    "index": i,
                    "enabled": chunk[0] == SLOT_ENABLED,
                    "weekdays_mask": chunk[1],
                    "start_time": f"{chunk[2]:02d}:{chunk[3]:02d}",
                    "end_time": f"{chunk[4]:02d}:{chunk[5]:02d}",
                    "temp_on_c": chunk[6],
                    "temp_off_c": chunk[7],
                }
            )
    else:
        return None

    enabled_slots = [s for s in slots if s["enabled"]]
    if not enabled_slots:
        mode = HEATING_MODE_DEFAULT
    elif (
        len(enabled_slots) == 1
        and enabled_slots[0]["index"] == 0
        and enabled_slots[0]["start_time"] == "00:00"
        and enabled_slots[0]["end_time"] == "23:59"
        and enabled_slots[0]["weekdays_mask"] == ALL_DAYS_MASK
        and enabled_slots[0]["temp_on_c"] == 18
        and enabled_slots[0]["temp_off_c"] == 22
    ):
        mode = HEATING_MODE_PERFORMANCE
    else:
        mode = HEATING_MODE_CUSTOM

    first = enabled_slots[0] if enabled_slots else slots[0]
    out: dict[str, Any] = {
        "heating_mode": mode,
        "heating_start_time": first["start_time"],
        "heating_end_time": first["end_time"],
        "heating_temp_on_c": first["temp_on_c"],
        "heating_temp_off_c": first["temp_off_c"],
        "heating_weekdays_mask": first["weekdays_mask"],
        "heating_slots": slots,
        "heating_frame_hex": clean.upper(),
    }
    for i, slot in enumerate(slots, start=1):
        out[f"heating_slot_{i}"] = format_slot_summary(slot)
        out[f"heating_slot_{i}_enabled"] = bool(slot["enabled"])
        out[f"heating_slot_{i}_data"] = {
            "enabled": bool(slot["enabled"]),
            "start_time": slot["start_time"],
            "end_time": slot["end_time"],
            "temp_on_c": slot["temp_on_c"],
            "temp_off_c": slot["temp_off_c"],
            "weekdays_mask": slot["weekdays_mask"],
            "weekdays": format_weekdays_mask(int(slot["weekdays_mask"])),
        }
    return out
