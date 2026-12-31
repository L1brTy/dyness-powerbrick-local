"""Unit and loopback tests for Dyness PowerBrick Local (synthetic fixtures only)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = ROOT / "custom_components" / "dyness_powerbrick_local"


def _load_integration_modules() -> tuple[
    types.ModuleType, types.ModuleType, types.ModuleType, types.ModuleType
]:
    """Load const/mqtt_codec/decoder/server without requiring Home Assistant installed."""
    pkg_name = "_dyness_pkg"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(PKG_DIR)]
        sys.modules[pkg_name] = pkg

    def _load(mod_name: str) -> types.ModuleType:
        full = f"{pkg_name}.{mod_name}"
        if full in sys.modules:
            return sys.modules[full]
        spec = importlib.util.spec_from_file_location(full, PKG_DIR / f"{mod_name}.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[full] = mod
        spec.loader.exec_module(mod)
        return mod

    _load("const")
    mqtt_codec = _load("mqtt_codec")
    decoder = _load("decoder")
    heating = _load("heating")
    server = _load("server")
    return mqtt_codec, decoder, heating, server


mqtt_codec, decoder, heating_mod, server_mod = _load_integration_modules()


def _make_frame(adr: int, cid1: int, rtn: int, info: bytes, *, bad_checksum: int = 0) -> str:
    info_hex = info.hex().upper()
    lenid = len(info_hex)
    lchksum = (~sum((lenid >> s) & 0xF for s in (0, 4, 8)) + 1) & 0xF
    length_field = (lchksum << 12) | lenid
    body = f"20{adr:02X}{cid1:02X}{rtn:02X}{length_field:04X}{info_hex}"
    chksum = ((~sum(ord(ch) for ch in body) + 1) + bad_checksum) & 0xFFFF
    return f"~{body}{chksum:04X}\r"


def _build_42h_info(
    adr: int,
    cells_mv: list[int],
    temps_c: list[float],
    current_a: float,
    voltage_v: float,
    remain_ah: float,
    total_ah: float,
    cycles: int,
) -> bytes:
    buf = bytearray([0x00, adr, len(cells_mv)])
    for mv in cells_mv:
        buf.extend(mv.to_bytes(2, "big"))
    buf.append(len(temps_c))
    for tc in temps_c:
        raw_t = int(round(tc * 10 + 2731))
        buf.extend(raw_t.to_bytes(2, "big"))
    buf.extend(int(round(current_a * 100)).to_bytes(2, "big", signed=True))
    buf.extend(int(round(voltage_v * 1000)).to_bytes(2, "big"))
    rem_mah = int(round(remain_ah * 1000))
    tot_mah = int(round(total_ah * 1000))
    buf.extend((rem_mah & 0xFFFF).to_bytes(2, "big"))
    buf.append(0x04)
    buf.extend((tot_mah & 0xFFFF).to_bytes(2, "big"))
    buf.extend(cycles.to_bytes(2, "big"))
    buf.extend(rem_mah.to_bytes(3, "big"))
    buf.extend(tot_mah.to_bytes(3, "big"))
    return bytes(buf)


def _build_65h_info() -> bytes:
    buf = bytearray(b"Battery-L Dyness TEST         ")
    buf.append(2)  # module_count
    buf.extend((5248).to_bytes(2, "big"))  # 52.48 V
    buf.extend((-125).to_bytes(2, "big", signed=True))  # -12.5 A (discharging)
    buf.extend([45, 99])  # SoC 45%, SoH 99%
    buf.extend((3282).to_bytes(2, "big"))
    buf.extend([1, 4])
    buf.extend((3279).to_bytes(2, "big"))
    buf.extend([2, 11])
    for val in (192, 0x0204, 175, 0x0102, 183, 0x0100, 241, 0x0100, 229, 0x0200):
        buf.extend(val.to_bytes(2, "big", signed=True))
    return bytes(buf)


def _build_63h_info() -> bytes:
    buf = bytearray()
    buf.extend((56500).to_bytes(2, "big"))
    buf.extend((48000).to_bytes(2, "big"))
    buf.extend((3140).to_bytes(2, "big"))
    buf.extend((3140).to_bytes(2, "big"))
    buf.append(0xC0)
    return bytes(buf)


def _build_sn_info(adr: int, sn: str) -> bytes:
    return bytes([adr]) + sn.encode("ascii").ljust(20, b"\x00")


def _build_44h_info(adr: int, cell_alarm: int = 0) -> bytes:
    buf = bytearray([0x00, adr, 16])
    alarms = [0] * 16
    alarms[0] = cell_alarm
    buf.extend(alarms)
    buf.extend([6, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x0E, 0x80, 0, 0])
    return bytes(buf)


class TestMetadataFiles(unittest.TestCase):
    def test_json_metadata_and_translations(self) -> None:
        hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
        self.assertIn("name", hacs)
        self.assertNotIn("domains", hacs)
        self.assertNotIn("iot_class", hacs)

        manifest = json.loads((PKG_DIR / "manifest.json").read_text(encoding="utf-8"))
        keys = list(manifest.keys())
        self.assertEqual(keys[:2], ["domain", "name"])
        self.assertEqual(keys[2:], sorted(keys[2:]))
        self.assertEqual(manifest["domain"], "dyness_powerbrick_local")
        self.assertEqual(manifest["requirements"], [])

        strings = json.loads((PKG_DIR / "strings.json").read_text(encoding="utf-8"))
        en = json.loads((PKG_DIR / "translations" / "en.json").read_text(encoding="utf-8"))
        de = json.loads((PKG_DIR / "translations" / "de.json").read_text(encoding="utf-8"))
        self.assertEqual(strings, en)
        self.assertEqual(
            set(en["entity"]["sensor"].keys()),
            set(de["entity"]["sensor"].keys()),
        )
        for platform in ("binary_sensor", "select", "switch", "button"):
            self.assertEqual(
                set(en["entity"][platform].keys()),
                set(de["entity"][platform].keys()),
            )
        self.assertEqual(
            set(en["config"]["step"]["user"]["data"].keys()),
            set(de["config"]["step"]["user"]["data"].keys()),
        )


class TestDecoder(unittest.TestCase):
    def test_decode_system_and_two_modules(self) -> None:
        dec = decoder.DynessDecoder(strict_checksum=False)
        sys_msg = {
            "dongleSn": "TESTDONGLE01",
            "timestamp": "1700000000000",
            "dataMap": {
                "65H": _make_frame(1, 0x46, 0, _build_65h_info()),
                "63H": _make_frame(1, 0x46, 0, _build_63h_info()),
            },
        }
        sys_res = dec.decode_data_message("/dyness/data/TESTDONGLE01", sys_msg)
        self.assertEqual(len(sys_res), 1)
        kind, key, state = sys_res[0]
        self.assertEqual((kind, key), ("system", "TESTDONGLE01"))
        self.assertEqual(state["module_count"], 2)
        self.assertEqual(state["system_voltage_v"], 52.48)
        self.assertEqual(state["system_current_a"], -12.5)
        self.assertEqual(state["system_power_w"], -656.0)
        self.assertEqual(state["system_soc_pct"], 45)
        self.assertEqual(state["system_soh_pct"], 99)
        self.assertEqual(state["temp_cell_max_c"], 19.2)
        self.assertEqual(state["temp_cell_min_c"], 17.5)
        self.assertEqual(state["temp_bms_max_c"], 24.1)
        self.assertEqual(state["charge_voltage_limit_v"], 56.5)
        self.assertEqual(state["discharge_current_limit_a"], 314.0)
        self.assertTrue(state["charge_enabled"])

        master_cells = [3280] * 15 + [3282]
        master_msg = {
            "dongleSn": "TESTDONGLE01",
            "timestamp": "1700000000500",
            "dataMap": {
                "42H": _make_frame(
                    2, 0x46, 0,
                    _build_42h_info(2, master_cells, [24.1, 18.0, 17.5, 17.8, 18.1], 1.25, 52.482, 141.3, 314.0, 12),
                ),
                "44H": _make_frame(2, 0x46, 0, _build_44h_info(2, 0)),
                "93H": _make_frame(2, 0x46, 0, _build_sn_info(2, "BMS00000000000001")),
                "94H": _make_frame(2, 0x46, 0, _build_sn_info(2, "PACK00000000000001")),
                "96H": _make_frame(2, 0x46, 0, bytes([2, 10, 11, 26, 16, 93])),
            },
        }
        m_res = dec.decode_data_message("/dyness/data/TESTDONGLE01", master_msg)
        self.assertEqual(len(m_res), 1)
        _, sn, m = m_res[0]
        self.assertEqual(sn, "PACK00000000000001")
        self.assertEqual(m["role"], "Master")
        self.assertEqual(m["soc_pct"], 45.0)
        self.assertEqual(m["current_a"], 1.25)
        self.assertEqual(m["battery_status"], "Charging")
        self.assertEqual(m["cell_diff_mv"], 2)
        self.assertEqual(m["cell_16_v"], 3.282)
        self.assertEqual(m["temp_bms_pcb_c"], 24.1)
        self.assertEqual(m["temp_cell_min_c"], 17.5)
        self.assertEqual(m["cycles"], 12)
        self.assertEqual(m["firmware_version"], "10.11.26.16.93")
        self.assertEqual(m["alarm_status"], "OK")

        alarm_info = _build_44h_info(2, cell_alarm=1)
        self.assertEqual(decoder.decode_44h(alarm_info)["alarm_status"], "Alarm")

        # Status flags: 0x0e80 (charging, heater off), 0x0e00 (idle, off), 0x0e60 (discharge+heating)
        normal_44 = decoder.decode_44h(_build_44h_info(2, 0))
        self.assertEqual(normal_44["status_flags_hex"], "0x0e80")
        self.assertFalse(normal_44["heating_active"])
        self.assertTrue(normal_44["status_bit_charge"])

        heating_buf = bytearray(_build_44h_info(2, 0))
        heating_buf[-3] = 0x60
        heating_44 = decoder.decode_44h(bytes(heating_buf))
        self.assertEqual(heating_44["status_flags_hex"], "0x0e60")
        self.assertTrue(heating_44["heating_active"])
        self.assertTrue(heating_44["status_bit_discharge"])

    def test_checksum_mismatch_modes(self) -> None:
        bad_frame = _make_frame(
            3, 0x46, 0,
            _build_42h_info(3, [3280] * 16, [22.9, 18.0, 18.2, 18.1, 19.2], -5.0, 52.48, 94.2, 314.0, 3),
            bad_checksum=7,
        )
        msg = {"dongleSn": "TESTDONGLE01", "dataMap": {"42H": bad_frame}}

        strict = decoder.DynessDecoder(strict_checksum=True)
        self.assertEqual(strict.decode_data_message("/dyness/data/TESTDONGLE01", msg), [])

        lenient = decoder.DynessDecoder(strict_checksum=False)
        res = lenient.decode_data_message("/dyness/data/TESTDONGLE01", msg)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0][2]["role"], "Slave")
        self.assertEqual(res[0][2]["battery_status"], "Discharging")
        self.assertEqual(res[0][2]["soc_pct"], 30.0)


class TestProxyServer(unittest.IsolatedAsyncioTestCase):
    async def test_tee_allowlist_blocks_ota_and_pubacks_cloud(self) -> None:
        cloud_rx: list[int] = []

        async def mock_cloud(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            try:
                conn = await mqtt_codec.read_mqtt_packet(r)
                assert conn is not None
                cloud_rx.append(conn[0])
                w.write(bytes([mqtt_codec.MQTT_CONNACK << 4, 0x02, 0x00, 0x00]))
                await w.drain()
                w.write(
                    mqtt_codec.encode_publish(
                        "/dyness/ota/TESTDONGLE01",
                        json.dumps({"cmd": "upgrade"}),
                        qos=1,
                        packet_id=77,
                    )
                )
                await w.drain()
                for _ in range(4):
                    pkt = await mqtt_codec.read_mqtt_packet(r)
                    if pkt is None:
                        break
                    cloud_rx.append(pkt[0])
                    if pkt[0] == mqtt_codec.MQTT_PINGREQ:
                        w.write(bytes([mqtt_codec.MQTT_PINGRESP << 4, 0x00]))
                        await w.drain()
            finally:
                w.close()
                await w.wait_closed()

        cloud_srv = await asyncio.start_server(mock_cloud, "127.0.0.1", 0)
        cloud_port = cloud_srv.sockets[0].getsockname()[1]

        events: list[tuple[str, str, dict]] = []
        proxy = server_mod.DynessMqttProxyServer(
            server_mod.ProxyConfig(
                listen_host="127.0.0.1",
                listen_port=0,
                proxy_mode="tee",
                cloud_filter_mode="allowlist",
                cloud_allow_topic_prefixes=[],
                upstream_hosts=["127.0.0.1"],
                upstream_port=cloud_port,
            ),
            lambda kind, key, state: events.append((kind, key, state)),
        )
        await proxy.async_start()
        try:
            r, w = await asyncio.open_connection("127.0.0.1", proxy.bound_port)
            dongle_json = json.dumps(
                {
                    "dongleSn": "TESTDONGLE01",
                    "model": "DAG-ZH-LV-3.3",
                    "manufacturer": "Dyness",
                    "firmwareVer": "Ver.L.2.2.15",
                    "hardwareVer": "1.0.1",
                    "acqCycle": "300",
                    "WiFi": {"SSID": "example-wifi", "ip": "192.0.2.10", "strength": "100"},
                }
            )
            stream = (
                mqtt_codec.encode_connect("TESTDONGLE01", "user", "pass")
                + mqtt_codec.encode_publish("/dyness/dongle/TESTDONGLE01", dongle_json)
                + bytes([mqtt_codec.MQTT_PINGREQ << 4, 0x00])
            )
            # Send fragmented TCP chunks
            for i in range(0, len(stream), 9):
                w.write(stream[i : i + 9])
                await w.drain()

            connack = await mqtt_codec.read_mqtt_packet(r)
            second = await mqtt_codec.read_mqtt_packet(r)
            self.assertEqual(connack[0], mqtt_codec.MQTT_CONNACK)
            # OTA PUBLISH must be blocked; next packet must be PINGRESP.
            self.assertEqual(second[0], mqtt_codec.MQTT_PINGRESP)
            w.close()
            await w.wait_closed()
            await asyncio.sleep(0.1)
        finally:
            await proxy.async_stop()
            cloud_srv.close()
            await cloud_srv.wait_closed()

        self.assertIn(mqtt_codec.MQTT_PUBACK, cloud_rx)
        self.assertTrue(any(k == "dongle" and key == "TESTDONGLE01" for k, key, _ in events))
        self.assertEqual(proxy.proxy_state["blocked_cloud_packets"], 1)
        self.assertEqual(proxy.proxy_state["last_blocked_cloud_tx"], "/dyness/ota/TESTDONGLE01")

    async def test_offline_mode_terminates_locally(self) -> None:
        events: list[tuple[str, str, dict]] = []
        proxy = server_mod.DynessMqttProxyServer(
            server_mod.ProxyConfig(
                listen_host="127.0.0.1",
                listen_port=0,
                proxy_mode="offline",
            ),
            lambda kind, key, state: events.append((kind, key, state)),
        )
        await proxy.async_start()
        try:
            r, w = await asyncio.open_connection("127.0.0.1", proxy.bound_port)
            w.write(mqtt_codec.encode_connect("TESTDONGLE02"))
            await w.drain()
            connack = await mqtt_codec.read_mqtt_packet(r)
            self.assertEqual(connack[0], mqtt_codec.MQTT_CONNACK)

            data_json = json.dumps(
                {
                    "dongleSn": "TESTDONGLE02",
                    "dataMap": {
                        "94H": _make_frame(2, 0x46, 0, _build_sn_info(2, "PACK00000000000099")),
                        "42H": _make_frame(
                            2, 0x46, 0,
                            _build_42h_info(2, [3300] * 16, [25.0, 20.0, 20.0, 20.0, 20.0], 0.0, 52.8, 157.0, 314.0, 1),
                        ),
                    },
                }
            )
            w.write(mqtt_codec.encode_publish("/dyness/data/TESTDONGLE02", data_json, qos=1, packet_id=5))
            await w.drain()
            puback = await mqtt_codec.read_mqtt_packet(r)
            self.assertEqual(puback[0], mqtt_codec.MQTT_PUBACK)

            w.write(bytes([mqtt_codec.MQTT_PINGREQ << 4, 0x00]))
            await w.drain()
            pingresp = await mqtt_codec.read_mqtt_packet(r)
            self.assertEqual(pingresp[0], mqtt_codec.MQTT_PINGRESP)
            w.close()
            await w.wait_closed()
        finally:
            await proxy.async_stop()

        self.assertTrue(
            any(k == "battery" and key == "PACK00000000000099" and st["soc_pct"] == 50.0 for k, key, st in events)
        )

    async def test_raw_cr_in_data_json_and_dongle_subtopic_isolation(self) -> None:
        events: list[tuple[str, str, dict]] = []
        proxy = server_mod.DynessMqttProxyServer(
            server_mod.ProxyConfig(
                listen_host="127.0.0.1",
                listen_port=0,
                proxy_mode="offline",
            ),
            lambda kind, key, state: events.append((kind, key, state)),
        )
        await proxy.async_start()
        try:
            r, w = await asyncio.open_connection("127.0.0.1", proxy.bound_port)
            w.write(mqtt_codec.encode_connect("TESTDONGLE03"))
            await w.drain()
            await mqtt_codec.read_mqtt_packet(r)

            dongle_info = json.dumps(
                {
                    "dongleSn": "TESTDONGLE03",
                    "model": "DAG-ZH-LV-3.3",
                    "acqCycle": "300",
                    "WiFi": {"SSID": "example-wifi", "ip": "192.0.2.10", "strength": "95"},
                }
            )
            w.write(mqtt_codec.encode_publish("/dyness/dongle/TESTDONGLE03", dongle_info))
            # Sub-topic reply must NOT overwrite dongle metadata with None.
            w.write(
                mqtt_codec.encode_publish(
                    "/dyness/dongle/set/TESTDONGLE03",
                    json.dumps({"dongleSn": "TESTDONGLE03", "result": "ok"}),
                )
            )
            # Simulate BL602 raw unescaped CR (0x0D) inside JSON string values.
            frame_94 = _make_frame(2, 0x46, 0, _build_sn_info(2, "PACK00000000000088"))
            frame_42 = _make_frame(
                2, 0x46, 0,
                _build_42h_info(2, [3300] * 16, [25.0, 20.0, 20.0, 20.0, 20.0], 0.0, 52.8, 157.0, 314.0, 1),
            )
            raw_json = (
                '{"dongleSn":"TESTDONGLE03","dataMap":'
                f'{{"94H":"{frame_94}","42H":"{frame_42}"}}}}'
            )
            w.write(mqtt_codec.encode_publish("/dyness/data/TESTDONGLE03", raw_json, qos=1, packet_id=9))
            await w.drain()
            puback = await mqtt_codec.read_mqtt_packet(r)
            self.assertEqual(puback[0], mqtt_codec.MQTT_PUBACK)
            w.close()
            await w.wait_closed()
            await asyncio.sleep(0.05)
        finally:
            await proxy.async_stop()

        dongle_events = [st for k, key, st in events if k == "dongle" and key == "TESTDONGLE03"]
        self.assertEqual(len(dongle_events), 1)
        self.assertEqual(dongle_events[0]["acq_cycle_s"], 300)
        self.assertEqual(dongle_events[0]["wifi_ssid"], "example-wifi")
        self.assertEqual(dongle_events[0]["wifi_strength"], 95)
        self.assertTrue(
            any(k == "battery" and key == "PACK00000000000088" and st["soc_pct"] == 50.0 for k, key, st in events)
        )

    async def test_local_heating_and_read_commands_offline(self) -> None:
        events: list[tuple[str, str, dict]] = []
        proxy = server_mod.DynessMqttProxyServer(
            server_mod.ProxyConfig(
                listen_host="127.0.0.1",
                listen_port=0,
                proxy_mode="offline",
            ),
            lambda kind, key, state: events.append((kind, key, state)),
        )
        await proxy.async_start()
        try:
            r, w = await asyncio.open_connection("127.0.0.1", proxy.bound_port)
            w.write(mqtt_codec.encode_connect("TESTDONGLE04"))
            await w.drain()
            await mqtt_codec.read_mqtt_packet(r)

            w.write(
                mqtt_codec.encode_publish(
                    "/dyness/keepalive/TESTDONGLE04",
                    json.dumps({"dongleSn": "TESTDONGLE04", "keepalive": "PINGREQ"}),
                )
            )
            await w.drain()
            await asyncio.sleep(0.05)

            ok_heat = await proxy.async_set_heating(
                "TESTDONGLE04",
                "custom",
                start_time="22:51",
                end_time="23:00",
                temp_on_c=14,
                temp_off_c=19,
            )
            self.assertTrue(ok_heat)
            pkt_ctrl = await mqtt_codec.read_mqtt_packet(r)
            assert pkt_ctrl is not None
            topic_c, _, _, body_c = mqtt_codec.parse_publish(pkt_ctrl[1], pkt_ctrl[2])
            self.assertEqual(topic_c, "/dyness/ctrl/TESTDONGLE04")
            ctrl_json = json.loads(body_c.decode("utf-8"))
            decoded = heating_mod.decode_heating_frame(ctrl_json["writes"])
            assert decoded is not None
            self.assertEqual(decoded["heating_mode"], "custom")
            self.assertEqual(decoded["heating_start_time"], "22:51")
            self.assertEqual(decoded["heating_end_time"], "23:00")
            self.assertEqual(decoded["heating_temp_on_c"], 14)
            self.assertEqual(decoded["heating_temp_off_c"], 19)

            ok_read = await proxy.async_read_register("TESTDONGLE04", heating_mod.REG_STATUS_010C)
            self.assertTrue(ok_read)
            pkt_read = await mqtt_codec.read_mqtt_packet(r)
            assert pkt_read is not None
            topic_r, _, _, body_r = mqtt_codec.parse_publish(pkt_read[1], pkt_read[2])
            self.assertEqual(topic_r, "/dyness/read/TESTDONGLE04")
            self.assertEqual(json.loads(body_r.decode("utf-8"))["reads"], "A00A010C010000915ED00D")

            # Simulate op=0x03 read reply (32-byte payload, no slot count/index)
            reply_payload = bytearray()
            reply_payload.extend([0xAA, 0x7F, 8, 30, 12, 0, 12, 18])
            for _ in range(3):
                reply_payload.extend([0x55, 0x7F, 0, 0, 0, 0, 10, 15])
            reply_body = b"\xA0\x0A\x01\x0D\x03\x00\x20" + bytes(reply_payload)
            reply_crc = heating_mod.crc16_xmodem(reply_body).to_bytes(2, "big")
            reply_hex = (reply_body + reply_crc + b"\xD0\x0D").hex().upper()
            w.write(
                mqtt_codec.encode_publish(
                    "/dyness/read/result/TESTDONGLE04",
                    json.dumps(
                        {
                            "dongleSn": "TESTDONGLE04",
                            "reads": "A00A010D010000E7EAD00D",
                            "result": reply_hex,
                        }
                    ),
                )
            )
            await w.drain()
            await asyncio.sleep(0.05)
            w.close()
            await w.wait_closed()
        finally:
            await proxy.async_stop()

        self.assertEqual(proxy.proxy_state["last_battery_reply"], "/dyness/read/result/TESTDONGLE04")
        dongle_custom = [
            st for k, key, st in events if k == "dongle" and key == "TESTDONGLE04" and st.get("heating_start_time") == "08:30"
        ]
        self.assertTrue(dongle_custom)
        self.assertEqual(dongle_custom[-1]["heating_end_time"], "12:00")
        self.assertEqual(dongle_custom[-1]["heating_mode"], "custom")
        self.assertIn("08:30–12:00", dongle_custom[-1]["heating_slot_1"])
        self.assertTrue(dongle_custom[-1]["heating_slot_1_enabled"])
        self.assertFalse(dongle_custom[-1]["heating_slot_2_enabled"])
        self.assertEqual(dongle_custom[-1]["heating_slot_1_data"]["weekdays"], "Mon-Sun")

    async def test_single_slot_update_preserves_other_slots(self) -> None:
        events: list[tuple[str, str, dict]] = []
        proxy = server_mod.DynessMqttProxyServer(
            server_mod.ProxyConfig(
                listen_host="127.0.0.1",
                listen_port=0,
                proxy_mode="offline",
            ),
            lambda kind, key, state: events.append((kind, key, state)),
        )
        await proxy.async_start()
        try:
            r, w = await asyncio.open_connection("127.0.0.1", proxy.bound_port)
            w.write(mqtt_codec.encode_connect("TESTDONGLE_SLOT"))
            await w.drain()
            await mqtt_codec.read_mqtt_packet(r)
            w.write(
                mqtt_codec.encode_publish(
                    "/dyness/keepalive/TESTDONGLE_SLOT",
                    json.dumps({"dongleSn": "TESTDONGLE_SLOT", "keepalive": "PINGREQ"}),
                )
            )
            await w.drain()
            await asyncio.sleep(0.05)

            await proxy.async_set_heating(
                "TESTDONGLE_SLOT",
                "custom",
                start_time="06:00",
                end_time="09:00",
                temp_on_c=11,
                temp_off_c=16,
            )
            await mqtt_codec.read_mqtt_packet(r)

            ok_slot2 = await proxy.async_set_heating_slot(
                "TESTDONGLE_SLOT",
                1,
                enabled=True,
                start_time="17:00",
                end_time="20:00",
                temp_on_c=12,
                temp_off_c=18,
                enforce_custom_hysteresis=True,
            )
            self.assertTrue(ok_slot2)
            pkt2 = await mqtt_codec.read_mqtt_packet(r)
            assert pkt2 is not None
            _, _, _, body2 = mqtt_codec.parse_publish(pkt2[1], pkt2[2])
            dec2 = heating_mod.decode_heating_frame(json.loads(body2.decode("utf-8"))["writes"])
            assert dec2 is not None
            self.assertTrue(dec2["heating_slot_1_enabled"])
            self.assertEqual(dec2["heating_slot_1_data"]["start_time"], "06:00")
            self.assertTrue(dec2["heating_slot_2_enabled"])
            self.assertEqual(dec2["heating_slot_2_data"]["start_time"], "17:00")
            self.assertEqual(dec2["heating_slot_2_data"]["temp_off_c"], 18)
            self.assertFalse(dec2["heating_slot_3_enabled"])
            self.assertFalse(dec2["heating_slot_4_enabled"])

            w.close()
            await w.wait_closed()
        finally:
            await proxy.async_stop()

    async def test_async_stop_does_not_deadlock_with_active_client(self) -> None:
        proxy = server_mod.DynessMqttProxyServer(
            server_mod.ProxyConfig(
                listen_host="127.0.0.1",
                listen_port=0,
                proxy_mode="offline",
            ),
            lambda kind, key, state: None,
        )
        await proxy.async_start()
        r, w = await asyncio.open_connection("127.0.0.1", proxy.bound_port)
        try:
            w.write(mqtt_codec.encode_connect("TESTDONGLE_STOP"))
            await w.drain()
            await mqtt_codec.read_mqtt_packet(r)
            # Keep client socket intentionally open while calling async_stop().
            await asyncio.wait_for(proxy.async_stop(), timeout=2.0)
        finally:
            w.close()
            try:
                await w.wait_closed()
            except OSError:
                pass
        self.assertEqual(proxy.proxy_state["connected_clients"], 0)


class TestHeatingCodec(unittest.TestCase):
    def test_read_and_write_frames_roundtrip(self) -> None:
        self.assertEqual(
            heating_mod.build_read_frame(heating_mod.REG_STATUS_010C),
            "A00A010C010000915ED00D",
        )
        self.assertEqual(
            heating_mod.build_read_frame(heating_mod.REG_HEATING),
            "A00A010D010000E7EAD00D",
        )
        for mode in ("default", "performance", "custom"):
            slots = heating_mod.build_heating_preset_slots(
                mode, start_time="08:00", end_time="16:30", temp_on_c=12, temp_off_c=18
            )
            frame = heating_mod.build_heating_write_frame(slots)
            parsed = heating_mod.decode_heating_frame(frame)
            assert parsed is not None
            self.assertEqual(parsed["heating_mode"], mode)

    def test_validation_rejects_bad_hysteresis_and_bounds(self) -> None:
        with self.assertRaises(ValueError):
            heating_mod.build_heating_preset_slots("custom", temp_on_c=15, temp_off_c=18)
        with self.assertRaises(ValueError):
            heating_mod.build_heating_preset_slots("custom", temp_on_c=5, temp_off_c=15)
        with self.assertRaises(ValueError):
            heating_mod.build_heating_preset_slots("custom", start_time="25:00", end_time="23:00")


if __name__ == "__main__":
    unittest.main()
