"""Decoder for Dyness PowerBrick Plus (DAG-ZH-LV-3.3) MQTT JSON + ASCII frames."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any

from .const import KIND_BATTERY, KIND_SYSTEM

_LOGGER = logging.getLogger(__name__)


def verify_dyness_checksum(frame: str) -> tuple[bool, str]:
    """Validate the 4-hex-digit two's-complement checksum on a ~... frame."""
    clean = frame.strip()
    if not clean.startswith("~") or len(clean) < 18:
        return False, clean
    body = clean[1:-4]
    given_hex = clean[-4:]
    try:
        given = int(given_hex, 16)
    except ValueError:
        return False, clean
    calc = (~sum(ord(ch) for ch in body) + 1) & 0xFFFF
    return given == calc, clean


def parse_dyness_ascii_frame(
    frame: str,
    *,
    strict_checksum: bool = False,
) -> tuple[int, int, bytes] | None:
    """
    Parse a Pylontech/Dyness ASCII frame.

    Layout: ~ VER(2) ADR(2) CID1(2) RTN(2) LENGTH(4) INFO(...) CHKSUM(4)
    Returns (adr, rtn, info_bytes) or None if malformed.
    """
    ok, clean = verify_dyness_checksum(frame)
    if not ok:
        if strict_checksum:
            _LOGGER.warning(
                "Dyness frame checksum mismatch (dropped): %s", clean[:64]
            )
            return None
        _LOGGER.debug(
            "Dyness frame checksum mismatch (accepted via lenid/TCP): %s",
            clean[:64],
        )

    try:
        adr = int(clean[3:5], 16)
        rtn = int(clean[7:9], 16)
        len_field = int(clean[9:13], 16)
        lenid = len_field & 0x0FFF
        info_hex = clean[13:-4]
        if len(info_hex) != lenid:
            _LOGGER.warning(
                "Dyness frame length mismatch (expected %d hex chars, got %d)",
                lenid,
                len(info_hex),
            )
            return None
        return adr, rtn, bytes.fromhex(info_hex)
    except ValueError as err:
        _LOGGER.warning("Failed to parse Dyness ASCII frame: %s", err)
        return None


def decode_42h(info: bytes, nominal_pack_voltage: float = 51.2) -> dict[str, Any]:
    """Decode module analog data (16 cell voltages, temperatures, I/V/P, Ah, cycles)."""
    if len(info) < 40:
        raise ValueError(f"42H frame too short: {len(info)} bytes")

    adr = info[1]
    cell_count = info[2]
    idx = 3

    cells_mv: list[int] = []
    for _ in range(cell_count):
        if idx + 2 > len(info):
            raise ValueError("42H truncated inside cell voltages")
        cells_mv.append(int.from_bytes(info[idx : idx + 2], "big"))
        idx += 2

    if idx >= len(info):
        raise ValueError("42H missing temperature count")
    temp_count = info[idx]
    idx += 1

    temps_c: list[float] = []
    for _ in range(temp_count):
        if idx + 2 > len(info):
            raise ValueError("42H truncated inside temperatures")
        raw_temp = int.from_bytes(info[idx : idx + 2], "big")
        temps_c.append(round((raw_temp - 2731) / 10.0, 1))
        idx += 2

    if idx + 9 > len(info):
        raise ValueError("42H truncated before pack summary")

    current_a = round(
        int.from_bytes(info[idx : idx + 2], "big", signed=True) / 100.0, 2
    )
    idx += 2
    voltage_v = round(int.from_bytes(info[idx : idx + 2], "big") / 1000.0, 3)
    idx += 2
    remain_16_mah = int.from_bytes(info[idx : idx + 2], "big")
    idx += 2
    user_def = info[idx]
    idx += 1
    total_16_mah = int.from_bytes(info[idx : idx + 2], "big")
    idx += 2

    cycles = 0
    if idx + 2 <= len(info):
        cycles = int.from_bytes(info[idx : idx + 2], "big")
        idx += 2

    # PowerBrick Plus (314 Ah) appends 24-bit mAh remaining/total values after cycles.
    if idx + 6 <= len(info):
        remain_ah = round(int.from_bytes(info[idx : idx + 3], "big") / 1000.0, 3)
        total_ah = round(int.from_bytes(info[idx + 3 : idx + 6], "big") / 1000.0, 3)
    else:
        remain_ah = round(remain_16_mah / 1000.0, 3)
        total_ah = round(total_16_mah / 1000.0, 3)

    soc = round((remain_ah / total_ah) * 100.0, 1) if total_ah > 0 else 0.0
    power_w = round(voltage_v * current_a, 2)
    if current_a > 0.05:
        status = "Charging"
    elif current_a < -0.05:
        status = "Discharging"
    else:
        status = "Idle"

    min_mv = min(cells_mv) if cells_mv else 0
    max_mv = max(cells_mv) if cells_mv else 0

    result: dict[str, Any] = {
        "adr": adr,
        "role": "Master" if adr == 2 else "Slave",
        "voltage_v": voltage_v,
        "current_a": current_a,
        "power_w": power_w,
        "battery_status": status,
        "soc_pct": soc,
        "remaining_ah": remain_ah,
        "total_ah": total_ah,
        "remaining_kwh": round(remain_ah * nominal_pack_voltage / 1000.0, 3),
        "usable_kwh": round(total_ah * nominal_pack_voltage / 1000.0, 3),
        "cycles": cycles,
        "cell_count": cell_count,
        "cell_min_v": round(min_mv / 1000.0, 3),
        "cell_max_v": round(max_mv / 1000.0, 3),
        "cell_diff_mv": max_mv - min_mv,
        "user_def": user_def,
    }
    for i, mv in enumerate(cells_mv, start=1):
        result[f"cell_{i:02d}_v"] = round(mv / 1000.0, 3)

    if temps_c:
        # Temp 0 matches the BMS/PCB max/min temperature reported in 65H.
        # Remaining entries correspond to the cell temperature probes.
        result["temp_bms_pcb_c"] = temps_c[0]
        cell_temps = temps_c[1:] if len(temps_c) > 1 else temps_c
        for i, tc in enumerate(cell_temps, start=1):
            result[f"temp_cell_{i}_c"] = tc
        result["temp_cell_min_c"] = min(cell_temps)
        result["temp_cell_max_c"] = max(cell_temps)

    return result


def decode_44h(info: bytes) -> dict[str, Any]:
    """Decode module alarm/protection flags."""
    if len(info) < 3:
        return {}
    cell_count = info[2]
    status_bytes = info[3 + cell_count :]
    cell_alarms = any(b != 0 for b in info[3 : 3 + cell_count])
    temp_count = status_bytes[0] if status_bytes else 0
    temp_alarms = any(b != 0 for b in status_bytes[1 : 1 + temp_count])
    other_alarms = status_bytes[1 + temp_count :]
    has_alarm = cell_alarms or temp_alarms or any(b != 0 for b in other_alarms[:3])
    out: dict[str, Any] = {
        "alarm_status": "Alarm" if has_alarm else "OK",
        "alarm_raw": info[3:].hex(),
    }
    if len(other_alarms) >= 6:
        flags_word = int.from_bytes(other_alarms[4:6], "big")
        status_byte = other_alarms[5]
        # Observed on DAG-ZH-LV-3.3: 0x0e80 (charging, heater off),
        # 0x0e00 (idle/low charge, heater off), 0x0e60 (discharging + heater on).
        out["status_flags_hex"] = f"0x{flags_word:04x}"
        out["status_bit_charge"] = bool(status_byte & 0x80)
        out["status_bit_discharge"] = bool(status_byte & 0x40)
        out["status_bit_heating"] = bool(status_byte & 0x20)
        out["heating_active"] = bool(status_byte & 0x20)
    return out


def decode_ascii_sn(info: bytes) -> str:
    """Decode ASCII serial number from 93H/94H frames."""
    if len(info) <= 1:
        return ""
    return info[1:].rstrip(b"\x00").decode("ascii", errors="ignore").strip()


def decode_96h(info: bytes) -> str:
    """Decode dotted firmware version from 96H frame."""
    if len(info) < 6:
        return ""
    return ".".join(str(b) for b in info[1:6])


def decode_63h(info: bytes) -> dict[str, Any]:
    """Decode system charge/discharge voltage and current limits from 63H frame."""
    if len(info) < 9:
        return {}
    flags = info[8]
    return {
        "charge_voltage_limit_v": round(int.from_bytes(info[0:2], "big") / 1000.0, 2),
        "discharge_voltage_limit_v": round(
            int.from_bytes(info[2:4], "big") / 1000.0, 2
        ),
        "charge_current_limit_a": round(int.from_bytes(info[4:6], "big") / 10.0, 1),
        "discharge_current_limit_a": round(int.from_bytes(info[6:8], "big") / 10.0, 1),
        "limit_flags_hex": f"0x{flags:02x}",
        "charge_enabled": bool(flags & 0x80),
        "discharge_enabled": bool(flags & 0x40),
    }


def decode_65h(info: bytes) -> dict[str, Any]:
    """Decode aggregate system telemetry from 65H frame."""
    if len(info) < 45:
        return {}
    name = info[:30].decode("ascii", errors="ignore").strip()
    rest = info[30:]
    out: dict[str, Any] = {
        "system_name": name,
        "module_count": rest[0],
        "system_voltage_v": round(int.from_bytes(rest[1:3], "big") / 100.0, 2),
        "system_current_a": round(
            int.from_bytes(rest[3:5], "big", signed=True) / 10.0, 1
        ),
        "system_soc_pct": rest[5],
        "system_soh_pct": rest[6],
        "cell_max_v": round(int.from_bytes(rest[7:9], "big") / 1000.0, 3),
        "cell_max_module": rest[9],
        "cell_max_index": rest[10],
        "cell_min_v": round(int.from_bytes(rest[11:13], "big") / 1000.0, 3),
        "cell_min_module": rest[13],
        "cell_min_index": rest[14],
    }
    if len(rest) >= 35:
        out["temp_cell_max_c"] = round(
            int.from_bytes(rest[15:17], "big", signed=True) / 10.0, 1
        )
        out["temp_cell_min_c"] = round(
            int.from_bytes(rest[19:21], "big", signed=True) / 10.0, 1
        )
        out["temp_cell_avg_c"] = round(
            int.from_bytes(rest[23:25], "big", signed=True) / 10.0, 1
        )
        out["temp_bms_max_c"] = round(
            int.from_bytes(rest[27:29], "big", signed=True) / 10.0, 1
        )
        out["temp_bms_min_c"] = round(
            int.from_bytes(rest[31:33], "big", signed=True) / 10.0, 1
        )
    out["system_power_w"] = round(out["system_voltage_v"] * out["system_current_a"], 1)
    return out


def decode_dongle_payload(topic: str, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Flatten a /dyness/dongle/<dongleSn> JSON payload."""
    dongle_sn = str(payload.get("dongleSn") or topic.rsplit("/", 1)[-1])
    wifi = payload.get("WiFi") or {}
    strength_raw = str(wifi.get("strength", ""))
    acq_raw = str(payload.get("acqCycle", ""))
    return dongle_sn, {
        "dongle_sn": dongle_sn,
        "model": payload.get("model"),
        "manufacturer": payload.get("manufacturer"),
        "firmware_version": payload.get("firmwareVer"),
        "hardware_version": payload.get("hardwareVer"),
        "acq_cycle_s": int(acq_raw) if acq_raw.isdigit() else acq_raw or None,
        "wifi_ssid": wifi.get("SSID"),
        "wifi_ip": wifi.get("ip"),
        "wifi_gateway": wifi.get("gatewayIP"),
        "wifi_strength": int(strength_raw) if strength_raw.isdigit() else None,
        "timestamp_ms": payload.get("timestamp"),
    }


@dataclass
class DynessDecoder:
    """Stateful decoder keeping ADR -> serial number and system summary merges."""

    strict_checksum: bool = False
    nominal_pack_voltage: float = 51.2
    adr_to_sn: dict[int, str] = field(default_factory=dict)
    last_system_state: dict[str, dict[str, Any]] = field(default_factory=dict)
    last_battery_state: dict[str, dict[str, Any]] = field(default_factory=dict)

    def decode_data_message(
        self, topic: str, payload: dict[str, Any]
    ) -> list[tuple[str, str, dict[str, Any]]]:
        """Parse a /dyness/data/<dongleSn> JSON message into state updates."""
        dongle_sn = str(payload.get("dongleSn") or topic.rsplit("/", 1)[-1])
        data_map = payload.get("dataMap")
        if not isinstance(data_map, dict):
            return []

        parsed_frames: dict[str, tuple[int, int, bytes]] = {}
        for key, raw_val in data_map.items():
            if not isinstance(raw_val, str) or not raw_val.startswith("~"):
                continue
            parsed = parse_dyness_ascii_frame(
                raw_val, strict_checksum=self.strict_checksum
            )
            if parsed is not None:
                parsed_frames[key.upper()] = parsed

        results: list[tuple[str, str, dict[str, Any]]] = []

        # Aggregate system frames (62H, 63H, 65H)
        sys_state = self.last_system_state.get(dongle_sn, {}).copy()
        sys_updated = False
        if "65H" in parsed_frames:
            _, _, info = parsed_frames["65H"]
            sys_state.update(decode_65h(info))
            sys_updated = True
        if "63H" in parsed_frames:
            _, _, info = parsed_frames["63H"]
            sys_state.update(decode_63h(info))
            sys_updated = True
        if "62H" in parsed_frames:
            _, _, info = parsed_frames["62H"]
            sys_state["system_alarm_raw"] = info.hex()
            sys_updated = True
        if sys_updated:
            sys_state["dongle_sn"] = dongle_sn
            sys_state["timestamp_ms"] = payload.get("timestamp")
            self.last_system_state[dongle_sn] = sys_state
            results.append((KIND_SYSTEM, dongle_sn, dict(sys_state)))

        # Per-module frames (94H, 93H, 96H, 42H, 44H)
        module_patch: dict[str, Any] = {}
        module_adr: int | None = None
        if "94H" in parsed_frames:
            adr, _, info = parsed_frames["94H"]
            sn = decode_ascii_sn(info)
            module_adr = adr
            if sn:
                self.adr_to_sn[adr] = sn
                module_patch["serial_number"] = sn
        if "93H" in parsed_frames:
            adr, _, info = parsed_frames["93H"]
            module_adr = module_adr if module_adr is not None else adr
            module_patch["module_sn"] = decode_ascii_sn(info)
        if "96H" in parsed_frames:
            adr, _, info = parsed_frames["96H"]
            module_adr = module_adr if module_adr is not None else adr
            fw = decode_96h(info)
            if fw:
                module_patch["firmware_version"] = fw
        if "42H" in parsed_frames:
            adr, _, info = parsed_frames["42H"]
            module_adr = module_adr if module_adr is not None else adr
            module_patch.update(decode_42h(info, self.nominal_pack_voltage))
        if "44H" in parsed_frames:
            adr, _, info = parsed_frames["44H"]
            module_adr = module_adr if module_adr is not None else adr
            module_patch.update(decode_44h(info))

        if module_patch and module_adr is not None:
            sn = module_patch.get("serial_number") or self.adr_to_sn.get(
                module_adr, f"{dongle_sn}_adr{module_adr:02d}"
            )
            batt_state = self.last_battery_state.get(sn, {}).copy()
            batt_state.update(module_patch)
            batt_state.setdefault("serial_number", sn)
            batt_state.setdefault("adr", module_adr)
            batt_state.setdefault("role", "Master" if module_adr == 2 else "Slave")
            batt_state["dongle_sn"] = dongle_sn
            batt_state["timestamp_ms"] = payload.get("timestamp")
            self.last_battery_state[sn] = batt_state
            results.append((KIND_BATTERY, sn, dict(batt_state)))

        return results
