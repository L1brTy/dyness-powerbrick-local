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
        self._dongle_state: dict[str, dict[str, Any]] = {}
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
            await self._server.wait_closed()
            self._server = None
        for task in list(self._client_tasks):
            task.cancel()
        if self._client_tasks:
            await asyncio.gather(*self._client_tasks, return_exceptions=True)
        self._client_tasks.clear()
        self.proxy_state["connected_clients"] = 0
        self._emit_proxy_state()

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

    def _handle_battery_publish(self, topic: str, payload_bytes: bytes) -> None:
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
            return

        if not isinstance(payload, dict):
            self._emit_proxy_state()
            return

        if topic.startswith("/dyness/keepalive/"):
            _LOGGER.debug("Keepalive from %s", payload.get("dongleSn"))
            self._emit_proxy_state()
            return

        topic_parts = topic.strip("/").split("/")
        if len(topic_parts) == 3 and topic_parts[:2] == ["dyness", "dongle"]:
            dongle_sn, flat = decode_dongle_payload(topic, payload)
            merged = self._dongle_state.get(dongle_sn, {}).copy()
            for key, value in flat.items():
                if value is not None:
                    merged[key] = value
            self._dongle_state[dongle_sn] = merged
            _LOGGER.debug(
                "Dongle %s model=%s fw=%s acqCycle=%s",
                dongle_sn,
                merged.get("model"),
                merged.get("firmware_version"),
                merged.get("acq_cycle_s"),
            )
            self._on_state(KIND_DONGLE, dongle_sn, dict(merged))
            self._emit_proxy_state()
            return

        if topic.startswith("/dyness/data/"):
            for kind, key, state in self.decoder.decode_data_message(topic, payload):
                self._on_state(kind, key, state)
            self._emit_proxy_state()
            return

        _LOGGER.info("Battery -> Cloud topic=%s (%d B)", topic, len(payload_bytes))
        self._emit_proxy_state()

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
                        self._handle_battery_publish(topic, payload)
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
            for writer in (cli_writer, up_writer):
                if writer is not None:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except OSError:
                        pass
            self.proxy_state["connected_clients"] = max(
                0, self.proxy_state["connected_clients"] - 1
            )
            self._emit_proxy_state()
            _LOGGER.info("Dyness client disconnected: %s", peer)
