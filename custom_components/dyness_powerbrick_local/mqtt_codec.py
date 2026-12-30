"""Minimal MQTT 3.1.1 packet codec (zero external dependencies)."""

from __future__ import annotations

import asyncio
import struct

MQTT_CONNECT = 1
MQTT_CONNACK = 2
MQTT_PUBLISH = 3
MQTT_PUBACK = 4
MQTT_PUBREC = 5
MQTT_PUBREL = 6
MQTT_PUBCOMP = 7
MQTT_SUBSCRIBE = 8
MQTT_SUBACK = 9
MQTT_UNSUBSCRIBE = 10
MQTT_UNSUBACK = 11
MQTT_PINGREQ = 12
MQTT_PINGRESP = 13
MQTT_DISCONNECT = 14

PKT_NAMES: dict[int, str] = {
    MQTT_CONNECT: "CONNECT",
    MQTT_CONNACK: "CONNACK",
    MQTT_PUBLISH: "PUBLISH",
    MQTT_PUBACK: "PUBACK",
    MQTT_PUBREC: "PUBREC",
    MQTT_PUBREL: "PUBREL",
    MQTT_PUBCOMP: "PUBCOMP",
    MQTT_SUBSCRIBE: "SUBSCRIBE",
    MQTT_SUBACK: "SUBACK",
    MQTT_UNSUBSCRIBE: "UNSUBSCRIBE",
    MQTT_UNSUBACK: "UNSUBACK",
    MQTT_PINGREQ: "PINGREQ",
    MQTT_PINGRESP: "PINGRESP",
    MQTT_DISCONNECT: "DISCONNECT",
}

ALWAYS_ALLOWED_CLOUD_TYPES: frozenset[int] = frozenset(
    {
        MQTT_CONNACK,
        MQTT_PUBACK,
        MQTT_PUBREC,
        MQTT_PUBREL,
        MQTT_PUBCOMP,
        MQTT_SUBACK,
        MQTT_UNSUBACK,
        MQTT_PINGRESP,
    }
)

MAX_PACKET_SIZE = 4 * 1024 * 1024


def encode_remaining_length(length: int) -> bytes:
    """Encode MQTT variable-length remaining length field."""
    out = bytearray()
    while True:
        byte = length % 128
        length //= 128
        if length > 0:
            byte |= 0x80
        out.append(byte)
        if length == 0:
            break
    return bytes(out)


def encode_mqtt_string(value: str) -> bytes:
    """Encode a length-prefixed UTF-8 MQTT string."""
    encoded = value.encode("utf-8")
    return struct.pack("!H", len(encoded)) + encoded


def encode_publish(
    topic: str,
    payload: bytes | str,
    qos: int = 0,
    retain: bool = False,
    packet_id: int | None = None,
) -> bytes:
    """Encode an MQTT PUBLISH packet."""
    data = payload.encode("utf-8") if isinstance(payload, str) else payload
    flags = ((qos & 0x03) << 1) | (1 if retain else 0)
    header_byte = (MQTT_PUBLISH << 4) | flags
    body = bytearray(encode_mqtt_string(topic))
    if qos > 0:
        body.extend(struct.pack("!H", packet_id if packet_id is not None else 1))
    body.extend(data)
    return bytes([header_byte]) + encode_remaining_length(len(body)) + bytes(body)


def encode_connect(
    client_id: str,
    username: str = "",
    password: str = "",
    keepalive: int = 30,
) -> bytes:
    """Encode an MQTT 3.1.1 CONNECT packet."""
    var_header = bytearray(encode_mqtt_string("MQTT"))
    var_header.append(0x04)  # Protocol level 4 (MQTT 3.1.1)
    flags = 0x02  # Clean session
    if username:
        flags |= 0x80
    if password:
        flags |= 0x40
    var_header.append(flags)
    var_header.extend(struct.pack("!H", keepalive))

    payload = bytearray(encode_mqtt_string(client_id))
    if username:
        payload.extend(encode_mqtt_string(username))
    if password:
        payload.extend(encode_mqtt_string(password))

    body = bytes(var_header) + bytes(payload)
    return bytes([MQTT_CONNECT << 4]) + encode_remaining_length(len(body)) + body


def parse_publish(flags: int, body: bytes) -> tuple[str, int, int | None, bytes]:
    """Parse an MQTT PUBLISH variable header and payload."""
    if len(body) < 2:
        raise ValueError("PUBLISH packet too short")
    topic_len = struct.unpack("!H", body[:2])[0]
    offset = 2 + topic_len
    if offset > len(body):
        raise ValueError("PUBLISH topic length exceeds packet body")
    topic = body[2:offset].decode("utf-8", errors="replace")
    qos = (flags >> 1) & 0x03
    packet_id: int | None = None
    if qos > 0:
        if offset + 2 > len(body):
            raise ValueError("PUBLISH missing packet identifier")
        packet_id = struct.unpack("!H", body[offset : offset + 2])[0]
        offset += 2
    return topic, qos, packet_id, body[offset:]


def parse_subscribe(body: bytes) -> tuple[int, list[tuple[str, int]]]:
    """Parse an MQTT SUBSCRIBE packet into (packet_id, [(topic, granted_qos), ...])."""
    if len(body) < 2:
        raise ValueError("SUBSCRIBE packet too short")
    packet_id = struct.unpack("!H", body[:2])[0]
    offset = 2
    subs: list[tuple[str, int]] = []
    while offset + 2 <= len(body):
        tlen = struct.unpack("!H", body[offset : offset + 2])[0]
        offset += 2
        if offset + tlen + 1 > len(body):
            break
        topic = body[offset : offset + tlen].decode("utf-8", errors="replace")
        offset += tlen
        req_qos = body[offset]
        offset += 1
        subs.append((topic, min(req_qos, 1)))
    return packet_id, subs


def parse_unsubscribe(body: bytes) -> int:
    """Extract packet identifier from an MQTT UNSUBSCRIBE packet."""
    if len(body) < 2:
        raise ValueError("UNSUBSCRIBE packet too short")
    return struct.unpack("!H", body[:2])[0]


async def read_mqtt_packet(
    reader: asyncio.StreamReader,
) -> tuple[int, int, bytes, bytes] | None:
    """
    Read one complete MQTT packet from a stream.

    Returns (pkt_type, flags, body, raw_bytes), or None on clean EOF.
    """
    first = await reader.read(1)
    if not first:
        return None
    byte1 = first[0]
    pkt_type = (byte1 >> 4) & 0x0F
    flags = byte1 & 0x0F

    raw_len = bytearray()
    multiplier = 1
    remaining_len = 0
    for _ in range(4):
        chunk = await reader.read(1)
        if not chunk:
            return None
        encoded = chunk[0]
        raw_len.append(encoded)
        remaining_len += (encoded & 0x7F) * multiplier
        if (encoded & 0x80) == 0:
            break
        multiplier *= 128
    else:
        raise ValueError("Malformed MQTT remaining length")

    if remaining_len > MAX_PACKET_SIZE:
        raise ValueError(f"MQTT packet too large: {remaining_len}")

    body = await reader.readexactly(remaining_len) if remaining_len else b""
    return pkt_type, flags, body, first + bytes(raw_len) + body
