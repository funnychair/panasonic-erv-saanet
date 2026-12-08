"""Configuration loading (TOML)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field


@dataclass
class MqttConfig:
    host: str
    port: int = 1883
    username: str = ""
    password: str = ""
    base_topic: str = "erv"
    client_id: str = "erv-saanet"


@dataclass
class UnitConfig:
    key: str
    name: str
    host: str
    port: int = 57223


@dataclass
class AgentConfig:
    mqtt: MqttConfig
    units: list[UnitConfig] = field(default_factory=list)
    poll_interval: int = 900
    retry_interval: int = 300
    offline_after: int = 1800
    request_timeout: float = 15.0
    service_gap: float = 15.0


def default_path() -> str:
    return os.environ.get("ERV_CONFIG", os.path.expanduser("~/.config/erv-local/config.toml"))


def load(path: str | None = None) -> AgentConfig:
    path = path or default_path()
    with open(path, "rb") as handle:
        raw = tomllib.load(handle)

    mqtt_raw = raw.get("mqtt", {})
    mqtt = MqttConfig(
        host=mqtt_raw.get("host", "127.0.0.1"),
        port=int(mqtt_raw.get("port", 1883)),
        username=mqtt_raw.get("username", ""),
        password=mqtt_raw.get("password", ""),
        base_topic=mqtt_raw.get("base_topic", "erv"),
        client_id=mqtt_raw.get("client_id", "erv-saanet"),
    )

    units = [
        UnitConfig(
            key=item["key"],
            name=item.get("name", item["key"]),
            host=item["host"],
            port=int(item.get("port", 57223)),
        )
        for item in raw.get("units", [])
    ]
    if not units:
        raise ValueError("config has no [[units]]")

    agent_raw = raw.get("agent", {})
    return AgentConfig(
        mqtt=mqtt,
        units=units,
        poll_interval=int(agent_raw.get("poll_interval", 900)),
        retry_interval=int(agent_raw.get("retry_interval", 300)),
        offline_after=int(agent_raw.get("offline_after", 1800)),
        request_timeout=float(agent_raw.get("request_timeout", 15.0)),
        service_gap=float(agent_raw.get("service_gap", 15.0)),
    )
