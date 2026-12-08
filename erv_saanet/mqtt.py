"""Tiny dependency-free MQTT 3.1.1 client (publish, subscribe, keepalive)."""

from __future__ import annotations

import select
import socket
import struct
import threading
import time


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value % 128
        value //= 128
        if value:
            byte |= 0x80
        out.append(byte)
        if not value:
            return bytes(out)


def _utf8(text: str) -> bytes:
    data = text.encode("utf-8")
    return struct.pack("!H", len(data)) + data


class MqttClient:
    def __init__(self, host: str, port: int = 1883, username: str = "", password: str = "",
                 client_id: str = "erv-saanet", keepalive: int = 60, timeout: float = 10.0):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.client_id = client_id
        self.keepalive = keepalive
        self.timeout = timeout
        self.sock: socket.socket | None = None
        self._buffer = b""
        self._last_sent = 0.0
        self._last_ping = 0.0
        self._lock = threading.Lock()

    # -- connection -------------------------------------------------
    def connect(self) -> None:
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self.sock.setblocking(False)
        self._buffer = b""
        flags = 0x02  # clean session
        payload = _utf8(self.client_id)
        if self.username:
            flags |= 0x80
            payload += _utf8(self.username)
            if self.password:
                flags |= 0x40
                payload += _utf8(self.password)
        variable = _utf8("MQTT") + bytes([4, flags]) + struct.pack("!H", self.keepalive)
        body = variable + payload
        self._send(b"\x10" + _varint(len(body)) + body)
        self._last_sent = time.monotonic()
        ack = self._recv_blocking(4)
        if len(ack) < 4 or ack[0] != 0x20 or ack[3] != 0:
            raise RuntimeError(f"CONNACK rejected: {ack!r}")

    def close(self) -> None:
        if not self.sock:
            return
        try:
            self.sock.sendall(b"\xe0\x00")
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass
        self.sock = None

    # -- low level --------------------------------------------------
    def _send(self, data: bytes) -> None:
        if not self.sock:
            raise RuntimeError("not connected")
        with self._lock:
            self.sock.sendall(data)
            self._last_sent = time.monotonic()

    def _recv_blocking(self, size: int) -> bytes:
        assert self.sock
        self.sock.setblocking(True)
        self.sock.settimeout(self.timeout)
        try:
            return self.sock.recv(size)
        finally:
            self.sock.setblocking(False)

    def _send_packet(self, header: int, body: bytes) -> None:
        self._send(bytes([header]) + _varint(len(body)) + body)

    # -- public API -------------------------------------------------
    def publish(self, topic: str, payload: str | bytes, retain: bool = False) -> None:
        data = payload.encode("utf-8") if isinstance(payload, str) else payload
        body = _utf8(topic) + data
        self._send_packet(0x30 | (0x01 if retain else 0x00), body)

    def subscribe(self, topics: list[str]) -> None:
        body = struct.pack("!H", 1)
        for index, topic in enumerate(topics):
            body += _utf8(topic) + bytes([0])
        self._send_packet(0x82, body)

    def ping(self) -> None:
        self._send(b"\xc0\x00")
        self._last_ping = time.monotonic()

    def poll(self, timeout: float = 1.0) -> list[tuple[str, bytes]]:
        """Return decoded PUBLISH messages; keeps the keepalive alive."""
        if not self.sock:
            raise RuntimeError("not connected")
        messages: list[tuple[str, bytes]] = []
        readable, _, _ = select.select([self.sock], [], [], timeout)
        if readable:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("broker closed the connection")
            self._buffer += chunk
        messages.extend(self._drain())

        now = time.monotonic()
        if now - self._last_sent > max(10, self.keepalive // 2):
            self.ping()
        return messages

    def _drain(self) -> list[tuple[str, bytes]]:
        out: list[tuple[str, bytes]] = []
        while True:
            parsed = self._parse_one()
            if parsed is None:
                return out
            topic, payload, qos, packet_id = parsed
            if qos == 1 and packet_id is not None:
                self._send_packet(0x40, struct.pack("!H", packet_id))
            if topic is not None:
                out.append((topic, payload))

    def _parse_one(self):
        buf = self._buffer
        if len(buf) < 2:
            return None
        header = buf[0]
        multiplier = 1
        length = 0
        index = 1
        while True:
            if index >= len(buf):
                return None
            byte = buf[index]
            index += 1
            length += (byte & 0x7F) * multiplier
            multiplier *= 128
            if not byte & 0x80:
                break
        if len(buf) < index + length:
            return None
        body = buf[index:index + length]
        self._buffer = buf[index + length:]

        packet_type = header & 0xF0
        if packet_type != 0x30:
            return None, b"", 0, None
        qos = (header >> 1) & 0x03
        topic_len = struct.unpack("!H", body[:2])[0]
        topic = body[2:2 + topic_len].decode("utf-8", "replace")
        rest = body[2 + topic_len:]
        packet_id = None
        if qos:
            packet_id = struct.unpack("!H", rest[:2])[0]
            rest = rest[2:]
        return topic, rest, qos, packet_id
