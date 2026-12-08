"""SAANET (Panasonic TaiSEIA) frame helpers.

Frames are 6 bytes: ``06 <type> <service> <hi> <lo> <xor>``.
Reads set ``hi/lo`` to ``FF FF``; writes set the high bit of the service byte
and carry the value in ``hi/lo``.
"""

from __future__ import annotations

TYPE_ERV = 0x0E

SERVICE_POWER = 0x00
SERVICE_MODE = 0x15
SERVICE_FAN = 0x56

POWER_VALUES = {0: "OFF", 1: "ON"}
MODE_VALUES = {1: "全熱換氣", 2: "普通換氣"}
FAN_VALUES = {0: "弱", 1: "強"}

SERVICE_NAMES = {
    SERVICE_POWER: "power",
    SERVICE_MODE: "mode",
    SERVICE_FAN: "fan",
}


def xor_checksum(data: bytes) -> int:
    checksum = 0
    for byte in data:
        checksum ^= byte
    return checksum


def build_frame(type_id: int, service: int, value: int, write: bool = False) -> bytes:
    """Build a request frame. ``value`` is ignored for reads."""
    service_byte = (0x80 | service) if write else (service & 0x7F)
    high = (value >> 8) & 0xFF
    low = value & 0xFF
    body = bytes([6, type_id & 0xFF, service_byte, high, low])
    return body + bytes([xor_checksum(body)])


def read_request(service: int) -> bytes:
    return build_frame(TYPE_ERV, service, 0xFFFF)


def write_request(service: int, value: int) -> bytes:
    return build_frame(TYPE_ERV, service, value, write=True)


def parse_reply(reply: bytes, request: bytes) -> tuple[int | None, str]:
    """Return ``(value, status)``.

    status is one of ``ok``, ``echo``, ``unsupported``, ``short``.
    An echo is a valid acknowledgement for a write but means the module is
    degraded when it answers a read.
    """
    if len(reply) < 6:
        return None, "short"
    if reply == request:
        return None, "echo"
    if reply[3] == 0xFF and reply[4] == 0xFF:
        return None, "unsupported"
    return ((reply[3] << 8) | reply[4]), "ok"


def decode(frame_hex: str) -> bytes:
    return bytes.fromhex(frame_hex.strip())


def describe(service: int, value: int | None) -> str:
    if value is None:
        return "unknown"
    table = {SERVICE_POWER: POWER_VALUES, SERVICE_MODE: MODE_VALUES, SERVICE_FAN: FAN_VALUES}.get(service, {})
    return table.get(value, str(value))
