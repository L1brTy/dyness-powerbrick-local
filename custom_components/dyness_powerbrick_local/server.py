"""Asyncio MQTT 3.1.1 tee & allowlist filter server for Dyness PowerBrick Plus."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
import json
import logging
import struct
from typing import Any

from .const import (
    FILTER_MODE_ALLOWLIST,
    FILTER_MODE_LOG,
    KIND_DONGLE,
    KIND_PROXY,
    PROXY_MODE_TEE,
    UPSTREAM_CONNECT_TIMEOUT,
)
from .decoder import DynessDecoder, decode_dongle_payload
from .heating import (
    ALL_DAYS_MASK,
    REG_HEATING,
    build_heating_preset_slots,
    build_heating_slot_update,
    build_heating_write_frame,
    build_read_frame,
    decode_heating_frame,
)
from .mqtt_codec import (
    ALWAYS_ALLOWED_CLOUD_TYPES,
    MQTT_CONNACK,
    MQTT_CONNECT,
    MQTT_DISCONNECT,
    MQTT_PINGREQ,
    MQTT_PINGRESP,
    MQTT_PUBACK,
    MQTT_PUBCOMP,
    MQTT_PUBLISH,
    MQTT_PUBREC,
    MQTT_PUBREL,
    MQTT_SUBACK,
    MQTT_SUBSCRIBE,
    MQTT_UNSUBACK,
    MQTT_UNSUBSCRIBE,
    PKT_NAMES,
    encode_publish,
    encode_remaining_length,
    parse_publish,
    parse_subscribe,
    parse_unsubscribe,
    read_mqtt_packet,
)

_LOGGER = logging.getLogger(__name__)

StateCallback = Callable[[str, str, dict[str, Any]], None]


@dataclass
class ProxyConfig:
    """Runtime settings for the local MQTT proxy server."""

    listen_host: str = "0.0.0.0"
    listen_port: int = 1885
    proxy_mode: str = PROXY_MODE_TEE
    cloud_filter_mode: str = FILTER_MODE_LOG
    cloud_allow_topic_prefixes: list[str] = field(default_factory=list)
    upstream_hosts: list[str] = field(default_factory=list)
    upstream_port: int = 1883
    strict_checksum: bool = False
    nominal_pack_voltage: float = 51.2


class DynessMqttProxyServer:
    """Accepts plaintext MQTT 3.1.1 connections from Dyness BL602 dongles."""

    def __init__(self, config: ProxyConfig, on_state: StateCallback) -> None:
        self.config = config
        self._on_state = on_state
        self.decoder = DynessDecoder(
            strict_checksum=config.strict_checksum,
            nominal_pack_voltage=config.nominal_pack_voltage,
        )
        self._server: asyncio.AbstractServer | None = None
        self._client_tasks: set[asyncio.Task[None]] = set()
        self._auto_read_tasks: set[asyncio.Task[None]] = set()
        self._auto_read_done: set[str] = set()
        self._dongle_state: dict[str, dict[str, Any]] = {}
        self._dongle_writers: dict[str, asyncio.StreamWriter] = {}
        self._proxy_key = f"port_{config.listen_port}"
        self.proxy_state: dict[str, Any] = {
            "connected_clients": 0,
            "packets_received": 0,
            "blocked_cloud_packets": 0,
            "last_packet_time": None,
            "last_cloud_tx": None,
            "last_cloud_tx_payload": None,
            "last_blocked_cloud_tx": None,
            "last_blocked_cloud_tx_payload": None,
            "last_battery_reply": None,
            "last_battery_reply_payload": None,
            "proxy_mode": config.proxy_mode,
            "cloud_filter_mode": config.cloud_filter_mode,
            "listen_port": config.listen_port,
        }

    @property
    def bound_port(self) -> int:
        if self._server and self._server.sockets:
            return int(self._server.sockets[0].getsockname()[1])
        return self.config.listen_port

    def _emit_proxy_state(self) -> None:
        self._on_state(KIND_PROXY, self._proxy_key, dict(self.proxy_state))

    def _cloud_packet_allowed(self, pkt_type: int, topic: str | None) -> bool:
        if self.config.cloud_filter_mode != FILTER_MODE_ALLOWLIST:
            return True
        if pkt_type in ALWAYS_ALLOWED_CLOUD_TYPES:
            return True
        if pkt_type == MQTT_PUBLISH and topic is not None:
            return any(
                topic.startswith(prefix)
                for prefix in self.config.cloud_allow_topic_prefixes
            )
        return False

    async def async_start(self) -> None:
        """Start listening for incoming dongle TCP connections."""
        self._server = await asyncio.start_server(
            self._handle_client_wrapper,
            self.config.listen_host,
            self.config.listen_port,
        )
        _LOGGER.info(
            "Dyness MQTT proxy listening on %s:%d (mode=%s, filter=%s)",
            self.config.listen_host,
            self.bound_port,
            self.config.proxy_mode,
            self.config.cloud_filter_mode,
        )
        self._emit_proxy_state()

    async def async_stop(self) -> None:
        """Close the listening socket and cancel active client sessions."""
        if self._server is not None:
            self._server.close()
        # Cancel active sessions and close sockets BEFORE wait_closed() so
        # Python 3.12+/3.14 asyncio never deadlocks during HA config reload.
        for task in list(self._auto_read_tasks):
            task.cancel()
        for task in list(self._client_tasks):
            task.cancel()
        for writer in list(self._dongle_writers.values()):
            writer.close()
        all_tasks = list(self._client_tasks | self._auto_read_tasks)
        if all_tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*all_tasks, return_exceptions=True),
                    timeout=3.0,
                )
            except TimeoutError:
                _LOGGER.debug("Timed out waiting for client tasks to stop")
        if self._server is not None:
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=3.0)
            except TimeoutError:
                _LOGGER.debug("Timed out waiting for server socket to close")
            self._server = None
        self._auto_read_tasks.clear()
        self._auto_read_done.clear()
        self._client_tasks.clear()
        self._dongle_writers.clear()
        self.proxy_state["connected_clients"] = 0
        self._emit_proxy_state()

    def connected_dongle_sns(self) -> list[str]:
        """Return currently connected dongle serial numbers."""
        return list(self._dongle_writers.keys())

    def _merge_dongle_state(self, dongle_sn: str, patch: dict[str, Any]) -> None:
        merged = self._dongle_state.get(dongle_sn, {}).copy()
        merged.setdefault("dongle_sn", dongle_sn)
        for key, value in patch.items():
            if value is not None:
                merged[key] = value
        self._dongle_state[dongle_sn] = merged
        self._on_state(KIND_DONGLE, dongle_sn, dict(merged))

    def _maybe_update_heating_from_payload(
        self, topic: str, payload: dict[str, Any]
    ) -> None:
        dongle_sn = str(payload.get("dongleSn") or topic.rsplit("/", 1)[-1])
        for field_name in ("result", "writes", "reads", "data"):
            raw_hex = payload.get(field_name)
            if isinstance(raw_hex, str) and raw_hex.upper().startswith("A00A010D"):
                decoded = decode_heating_frame(raw_hex)
                if decoded is not None:
                    self._merge_dongle_state(dongle_sn, decoded)
                    return

    async def async_send_command(
        self, dongle_sn: str | None, topic: str, payload: dict[str, Any]
    ) -> bool:
        """Inject a local MQTT PUBLISH command directly to a connected dongle."""
        target_sn = dongle_sn
        if not target_sn:
            if not self._dongle_writers:
                return False
            target_sn = next(iter(self._dongle_writers))
        writer = self._dongle_writers.get(target_sn)
        if writer is None or writer.is_closing():
            return False
        raw = encode_publish(
            topic,
            json.dumps(payload, separators=(",", ":")),
            qos=0,
        )
        writer.write(raw)
        await writer.drain()
        _LOGGER.info(
            "LOCAL_TX topic=%s payload=%s",
            topic,
            json.dumps(payload, separators=(",", ":"))[:300],
        )
        return True

    async def async_set_heating(
        self,
        dongle_sn: str | None,
        mode: str,
        *,
        start_time: str = "00:00",
        end_time: str = "23:59",
        temp_on_c: int = 10,
        temp_off_c: int = 15,
        weekdays_mask: int = ALL_DAYS_MASK,
    ) -> bool:
        """Build and send a validated heating mode/schedule frame (0x010D)."""
        target_sn = dongle_sn or next(iter(self._dongle_writers), None)
        if not target_sn:
            return False
        slots = build_heating_preset_slots(
            mode,
            start_time=start_time,
            end_time=end_time,
            temp_on_c=temp_on_c,
            temp_off_c=temp_off_c,
            weekdays_mask=weekdays_mask,
        )
        frame_hex = build_heating_write_frame(slots)
        payload = {
            "version": None,
            "dongleSn": target_sn,
            "timestamp": str(int(datetime.now(UTC).timestamp() * 1_000_000_000)),
            "deviceSn": None,
            "writes": frame_hex,
            "result": None,
        }
        ok = await self.async_send_command(
            target_sn, f"/dyness/ctrl/{target_sn}", payload
        )
        if ok:
            decoded = decode_heating_frame(frame_hex)
            if decoded is not None:
                self._merge_dongle_state(target_sn, decoded)
        return ok

    async def async_set_heating_slot(
        self,
        dongle_sn: str | None,
        slot_index: int,
        *,
        enabled: bool | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
        temp_on_c: int | None = None,
        temp_off_c: int | None = None,
        weekdays_mask: int | None = None,
        enforce_custom_hysteresis: bool = False,
    ) -> bool:
        """Update one of the 4 heating schedule slots while preserving the others."""
        target_sn = dongle_sn or next(iter(self._dongle_writers), None)
        if not target_sn:
            return False
        current_slots = self._dongle_state.get(target_sn, {}).get("heating_slots")
        if not isinstance(current_slots, list) or len(current_slots) != 4:
            raise ValueError(
                "Heating schedule not loaded yet; press Read heating config (0x010D) first"
            )
        slots = build_heating_slot_update(
            current_slots,
            slot_index,
            enabled=enabled,
            start_time=start_time,
            end_time=end_time,
            temp_on_c=temp_on_c,
            temp_off_c=temp_off_c,
            weekdays_mask=weekdays_mask,
            enforce_custom_hysteresis=enforce_custom_hysteresis,
        )
        frame_hex = build_heating_write_frame(slots)
        payload = {
            "version": None,
            "dongleSn": target_sn,
            "timestamp": str(int(datetime.now(UTC).timestamp() * 1_000_000_000)),
            "deviceSn": None,
            "writes": frame_hex,
            "result": None,
        }
        ok = await self.async_send_command(
            target_sn, f"/dyness/ctrl/{target_sn}", payload
        )
        if ok:
            decoded = decode_heating_frame(frame_hex)
            if decoded is not None:
                self._merge_dongle_state(target_sn, decoded)
        return ok

    def _schedule_initial_heating_read(self, dongle_sn: str) -> None:
        if dongle_sn in self._auto_read_done:
            return
        if "heating_slots" in self._dongle_state.get(dongle_sn, {}):
            self._auto_read_done.add(dongle_sn)
            return
        self._auto_read_done.add(dongle_sn)

        async def _auto_read() -> None:
            try:
                await asyncio.sleep(2.0)
                if dongle_sn in self._dongle_writers:
                    await self.async_read_register(dongle_sn, REG_HEATING)
            except asyncio.CancelledError:
                raise
            except Exception as err:
                _LOGGER.debug("Initial 0x010D auto-read failed for %s: %s", dongle_sn, err)

        task = asyncio.create_task(_auto_read())
        self._auto_read_tasks.add(task)
        task.add_done_callback(self._auto_read_tasks.discard)

    async def async_read_register(
        self, dongle_sn: str | None, register: int = REG_HEATING
    ) -> bool:
        """Send a read-only /dyness/read/<dongleSn> command."""
        target_sn = dongle_sn or next(iter(self._dongle_writers), None)
        if not target_sn:
            return False
        payload = {
            "version": None,
            "dongleSn": target_sn,
            "timestamp": str(int(datetime.now(UTC).timestamp() * 1_000_000_000)),
            "deviceSn": None,
            "reads": build_read_frame(register),
            "result": None,
        }
        return await self.async_send_command(
            target_sn, f"/dyness/read/{target_sn}", payload
        )

    async def async_test_acq_cycle(
        self,
        dongle_sn: str | None,
        acq_cycle_s: int,
        *,
        payload_format: str = "top_level",
    ) -> bool:
        """Send an experimental /dyness/dongle/set/<sn> acqCycle config."""
        target_sn = dongle_sn or next(iter(self._dongle_writers), None)
        if not target_sn:
            return False
        if not (10 <= int(acq_cycle_s) <= 3600):
            raise ValueError("acq_cycle_s must be 10..3600")
        now_ms = int(datetime.now(UTC).timestamp() * 1000)
        val_int = int(acq_cycle_s)
        val_str = str(val_int)
        payload: dict[str, Any] = {
            "version": "0.2",
            "dongleSn": target_sn,
            "timestamp": str(now_ms * 1_000_000),
        }
        if payload_format == "config":
            payload["config"] = {"acqCycle": val_str}
        elif payload_format == "top_level_int":
            payload["acqCycle"] = val_int
        elif payload_format == "config_int":
            payload["config"] = {"acqCycle": val_int}
        else:
            payload["acqCycle"] = val_str
        return await self.async_send_command(
            target_sn, f"/dyness/dongle/set/{target_sn}", payload
        )

    async def _connect_upstream(
        self,
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, str] | None:
        for host in self.config.upstream_hosts:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(host, self.config.upstream_port),
                    timeout=UPSTREAM_CONNECT_TIMEOUT,
                )
                return reader, writer, host
            except OSError as err:
                _LOGGER.warning(
                    "Upstream %s:%d unreachable: %s",
                    host,
                    self.config.upstream_port,
                    err,
                )
            except TimeoutError:
                _LOGGER.warning(
                    "Upstream %s:%d timed out", host, self.config.upstream_port
                )
        return None

    def _handle_battery_publish(
        self,
        topic: str,
        payload_bytes: bytes,
        cli_writer: asyncio.StreamWriter,
    ) -> str | None:
        self.proxy_state["packets_received"] += 1
        self.proxy_state["last_packet_time"] = datetime.now(UTC)

        text = payload_bytes.decode("utf-8", errors="replace").strip()
        try:
            # BL602 firmware embeds raw CR (0x0D) inside Pylontech frame JSON strings.
            payload = json.loads(text, strict=False)
        except json.JSONDecodeError as err:
            _LOGGER.warning(
                "Battery -> Cloud invalid JSON topic=%s (%d B): %s",
                topic,
                len(payload_bytes),
                err,
            )
            self._emit_proxy_state()
            return None

        if not isinstance(payload, dict):
            self._emit_proxy_state()
            return None

        dongle_sn_raw = payload.get("dongleSn")
        dongle_sn = str(dongle_sn_raw) if dongle_sn_raw else None
        if dongle_sn:
            self._dongle_writers[dongle_sn] = cli_writer
            self._schedule_initial_heating_read(dongle_sn)

        if topic.startswith("/dyness/keepalive/"):
            _LOGGER.debug("Keepalive from %s", dongle_sn)
            self._emit_proxy_state()
            return dongle_sn

        topic_parts = topic.strip("/").split("/")
        if len(topic_parts) == 3 and topic_parts[:2] == ["dyness", "dongle"]:
            parsed_sn, flat = decode_dongle_payload(topic, payload)
            self._dongle_writers[parsed_sn] = cli_writer
            self._merge_dongle_state(parsed_sn, flat)
            merged = self._dongle_state[parsed_sn]
            _LOGGER.debug(
                "Dongle %s model=%s fw=%s acqCycle=%s",
                parsed_sn,
                merged.get("model"),
                merged.get("firmware_version"),
                merged.get("acq_cycle_s"),
            )
            self._emit_proxy_state()
            return parsed_sn

        if topic.startswith("/dyness/data/"):
            for kind, key, state in self.decoder.decode_data_message(topic, payload):
                self._on_state(kind, key, state)
            self._emit_proxy_state()
            return dongle_sn

        preview = text[:500]
        self.proxy_state["last_battery_reply"] = topic
        self.proxy_state["last_battery_reply_payload"] = preview
        self._maybe_update_heating_from_payload(topic, payload)
        _LOGGER.info("Battery -> Cloud reply topic=%s payload=%s", topic, preview)
        self._emit_proxy_state()
        return dongle_sn

    async def _handle_client_wrapper(
        self, cli_reader: asyncio.StreamReader, cli_writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._client_tasks.add(task)
        try:
            await self._handle_client(cli_reader, cli_writer)
        finally:
            if task is not None:
                self._client_tasks.discard(task)

    async def _handle_client(
        self, cli_reader: asyncio.StreamReader, cli_writer: asyncio.StreamWriter
    ) -> None:
        peer = cli_writer.get_extra_info("peername")
        session_dongles: set[str] = set()
        self.proxy_state["connected_clients"] += 1
        self._emit_proxy_state()
        _LOGGER.info("Dyness client connected from %s", peer)

        up_reader: asyncio.StreamReader | None = None
        up_writer: asyncio.StreamWriter | None = None
        if self.config.proxy_mode == PROXY_MODE_TEE and self.config.upstream_hosts:
            conn = await self._connect_upstream()
            if conn is not None:
                up_reader, up_writer, up_host = conn
                _LOGGER.info(
                    "Relaying %s <-> %s:%d", peer, up_host, self.config.upstream_port
                )
            else:
                _LOGGER.warning(
                    "All upstreams unreachable; handling %s locally", peer
                )

        async def _offline_respond(pkt_type: int, flags: int, body: bytes) -> None:
            if pkt_type == MQTT_CONNECT:
                cli_writer.write(bytes([MQTT_CONNACK << 4, 0x02, 0x00, 0x00]))
                await cli_writer.drain()
            elif pkt_type == MQTT_PINGREQ:
                cli_writer.write(bytes([MQTT_PINGRESP << 4, 0x00]))
                await cli_writer.drain()
            elif pkt_type == MQTT_SUBSCRIBE:
                pid, subs = parse_subscribe(body)
                _LOGGER.debug(
                    "Offline SUBACK for %s topics=%s", peer, [t for t, _ in subs]
                )
                resp = struct.pack("!H", pid) + bytes(q for _, q in subs)
                cli_writer.write(
                    bytes([MQTT_SUBACK << 4]) + encode_remaining_length(len(resp)) + resp
                )
                await cli_writer.drain()
            elif pkt_type == MQTT_UNSUBSCRIBE:
                pid = parse_unsubscribe(body)
                cli_writer.write(
                    bytes([MQTT_UNSUBACK << 4, 0x02]) + struct.pack("!H", pid)
                )
                await cli_writer.drain()
            elif pkt_type == MQTT_PUBLISH:
                _, qos, pid, _ = parse_publish(flags, body)
                if qos == 1 and pid is not None:
                    cli_writer.write(
                        bytes([MQTT_PUBACK << 4, 0x02]) + struct.pack("!H", pid)
                    )
                    await cli_writer.drain()
                elif qos == 2 and pid is not None:
                    cli_writer.write(
                        bytes([MQTT_PUBREC << 4, 0x02]) + struct.pack("!H", pid)
                    )
                    await cli_writer.drain()
            elif pkt_type == MQTT_PUBREL and len(body) >= 2:
                cli_writer.write(bytes([MQTT_PUBCOMP << 4, 0x02]) + body[:2])
                await cli_writer.drain()

        async def pump_battery_to_cloud() -> None:
            while True:
                pkt = await read_mqtt_packet(cli_reader)
                if pkt is None:
                    break
                pkt_type, flags, body, raw = pkt
                if pkt_type == MQTT_PUBLISH:
                    try:
                        topic, _, _, payload = parse_publish(flags, body)
                        seen_sn = self._handle_battery_publish(
                            topic, payload, cli_writer
                        )
                        if seen_sn:
                            session_dongles.add(seen_sn)
                    except Exception as err:
                        _LOGGER.warning("Failed to parse battery PUBLISH: %s", err)
                elif pkt_type == MQTT_SUBSCRIBE:
                    try:
                        _, subs = parse_subscribe(body)
                        _LOGGER.info("Battery SUBSCRIBE %s", subs)
                    except Exception as err:
                        _LOGGER.warning("Failed to parse battery SUBSCRIBE: %s", err)
                elif pkt_type == MQTT_CONNECT:
                    _LOGGER.info(
                        "Battery CONNECT received from %s (credentials redacted)", peer
                    )
                elif pkt_type != MQTT_PINGREQ:
                    _LOGGER.debug(
                        "Battery -> Cloud %s (%d B)",
                        PKT_NAMES.get(pkt_type, pkt_type),
                        len(body),
                    )

                if up_writer is not None:
                    up_writer.write(raw)
                    await up_writer.drain()
                else:
                    await _offline_respond(pkt_type, flags, body)

                if pkt_type == MQTT_DISCONNECT:
                    break

        async def pump_cloud_to_battery() -> None:
            assert up_reader is not None
            while True:
                pkt = await read_mqtt_packet(up_reader)
                if pkt is None:
                    break
                pkt_type, flags, body, raw = pkt
                topic: str | None = None
                qos = 0
                pid: int | None = None
                payload_preview = ""
                if pkt_type == MQTT_PUBLISH:
                    try:
                        topic, qos, pid, payload = parse_publish(flags, body)
                        payload_preview = payload.decode("utf-8", errors="replace")[
                            :500
                        ]
                    except Exception as err:
                        _LOGGER.warning("Failed to parse cloud PUBLISH: %s", err)
                elif pkt_type != MQTT_PINGRESP:
                    _LOGGER.debug(
                        "Cloud -> Battery %s (%d B)",
                        PKT_NAMES.get(pkt_type, pkt_type),
                        len(body),
                    )

                allowed = self._cloud_packet_allowed(pkt_type, topic)
                if pkt_type == MQTT_PUBLISH:
                    self.proxy_state["last_cloud_tx"] = topic or "unknown"
                    self.proxy_state["last_cloud_tx_payload"] = payload_preview
                    if allowed:
                        _LOGGER.warning(
                            "CLOUD_TX [ALLOW] topic=%s payload=%s",
                            topic,
                            payload_preview,
                        )
                        if topic and topic.startswith("/dyness/ctrl/"):
                            try:
                                parsed_tx = json.loads(payload_preview, strict=False)
                                if isinstance(parsed_tx, dict):
                                    self._maybe_update_heating_from_payload(
                                        topic, parsed_tx
                                    )
                            except json.JSONDecodeError:
                                pass
                    else:
                        self.proxy_state["blocked_cloud_packets"] += 1
                        self.proxy_state["last_blocked_cloud_tx"] = topic or "unknown"
                        self.proxy_state["last_blocked_cloud_tx_payload"] = (
                            payload_preview
                        )
                        _LOGGER.warning(
                            "CLOUD_TX [BLOCK] topic=%s payload=%s",
                            topic,
                            payload_preview,
                        )
                        if qos == 1 and pid is not None and up_writer is not None:
                            # Acknowledge blocked QoS 1 commands so the cloud stops retrying.
                            up_writer.write(
                                bytes([MQTT_PUBACK << 4, 0x02])
                                + struct.pack("!H", pid)
                            )
                            await up_writer.drain()
                    self._emit_proxy_state()

                if allowed:
                    cli_writer.write(raw)
                    await cli_writer.drain()

        tasks: list[asyncio.Task[None]] = [
            asyncio.create_task(pump_battery_to_cloud())
        ]
        if up_reader is not None:
            tasks.append(asyncio.create_task(pump_cloud_to_battery()))

        try:
            done, pending = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_COMPLETED
            )
            for pending_task in pending:
                pending_task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for finished in done:
                finished.result()
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        except Exception as err:
            _LOGGER.warning("Dyness session %s ended: %s", peer, err)
        finally:
            for sn in session_dongles:
                if self._dongle_writers.get(sn) is cli_writer:
                    self._dongle_writers.pop(sn, None)
                    self._auto_read_done.discard(sn)
            for writer in (cli_writer, up_writer):
                if writer is not None:
                    writer.close()
                    try:
                        await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
                    except (OSError, TimeoutError):
                        pass
            self.proxy_state["connected_clients"] = max(
                0, self.proxy_state["connected_clients"] - 1
            )
            self._emit_proxy_state()
            _LOGGER.info("Dyness client disconnected: %s", peer)
