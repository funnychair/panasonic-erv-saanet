"""Minimal SOAP client for the CZ-T006 / CZ-T012 SAANET endpoint."""

from __future__ import annotations

import re
import urllib.request

from .protocol import build_frame, parse_reply, read_request, write_request

SOAP_NS = "urn:schemas-upnp-org:service:SwitchPower:1"
CONTROL_PATH = "/SmartHome/Control"
DEVICE_XML_PATH = "/device.xml"
RET_RE = re.compile(r"<RetSaanetValue>([^<]*)</RetSaanetValue>")


class SaanetError(RuntimeError):
    pass


class SaanetClient:
    def __init__(self, host: str, port: int = 57223, timeout: float = 15.0):
        self.host = host
        self.port = port
        self.timeout = timeout

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _post(self, frame: bytes) -> str:
        envelope = (
            '<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            f'<u:SetSaanet xmlns:u="{SOAP_NS}"><NewSaanetValue>{frame.hex().upper()}</NewSaanetValue>'
            "</u:SetSaanet></s:Body></s:Envelope>"
        )
        request = urllib.request.Request(
            self.base_url + CONTROL_PATH,
            data=envelope.encode(),
            headers={
                "Content-Type": 'text/xml; charset="utf-8"',
                "SOAPACTION": f'"{SOAP_NS}#SetSaanet"',
                "Connection": "close",
            },
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            body = response.read().decode("utf-8", "replace")
        match = RET_RE.search(body)
        if not match:
            raise SaanetError("no RetSaanetValue in response")
        return match.group(1).strip()

    def device_xml(self) -> str:
        request = urllib.request.Request(self.base_url + DEVICE_XML_PATH)
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return response.read().decode("utf-8", "replace")

    def read(self, service: int) -> tuple[int | None, str, str]:
        frame = read_request(service)
        reply_hex = self._post(frame)
        try:
            reply = bytes.fromhex(reply_hex)
        except ValueError as err:
            raise SaanetError(f"bad hex reply: {reply_hex!r}") from err
        value, status = parse_reply(reply, frame)
        return value, status, reply_hex

    def write(self, service: int, value: int) -> tuple[bool, str]:
        frame = write_request(service, value)
        reply_hex = self._post(frame)
        try:
            reply = bytes.fromhex(reply_hex)
        except ValueError:
            return False, reply_hex
        return reply == frame, reply_hex


def probe(host: str, port: int = 57223, timeout: float = 10.0) -> dict[str, str]:
    """Return the device.xml identity fields for a host."""
    import xml.etree.ElementTree as ET

    client = SaanetClient(host, port, timeout)
    root = ET.fromstring(client.device_xml())
    wanted = ("friendlyName", "modelName", "modelNumber", "modelDescription", "UDN")
    info: dict[str, str] = {}
    for element in root.iter():
        tag = element.tag.split("}", 1)[-1]
        if tag in wanted:
            info[tag] = (element.text or "").strip()
    return info
