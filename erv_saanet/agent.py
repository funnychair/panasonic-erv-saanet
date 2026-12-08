"""MQTT agent: bridges Panasonic ERV units (SAANET) to Home Assistant.

Polls power / ventilation mode / fan speed every ``poll_interval`` seconds and
accepts write commands on ``<base>/<unit>/set/<field>``. Commands are verified
by reading the register back before the new state is published.
"""

from __future__ import annotations

import json
import logging
import signal
import sys
import threading
import time

from . import config as config_module
from .mqtt import MqttClient
from .protocol import (
    FAN_VALUES,
    MODE_VALUES,
    SERVICE_FAN,
    SERVICE_MODE,
    SERVICE_POWER,
    write_request,
)
from .saanet import SaanetClient, SaanetError

LOG = logging.getLogger("erv_saanet")

CLIMATE_DISCOVERY = "homeassistant/climate/{key}/config"

MODE_COMMAND_ALIASES = {
    "全熱換氣": 1,
    "普通換氣": 2,
    "1": 1,
    "2": 2,
}
FAN_COMMAND_ALIASES = {
    "弱": 0,
    "強": 1,
    "0": 0,
    "1": 1,
}
POWER_COMMAND_ALIASES = {
    "ON": 1,
    "OFF": 0,
    "on": 1,
    "off": 0,
    "1": 1,
    "0": 0,
}

COMMANDS = {
    "power": (SERVICE_POWER, POWER_COMMAND_ALIASES),
    "mode": (SERVICE_MODE, MODE_COMMAND_ALIASES),
    "fan": (SERVICE_FAN, FAN_COMMAND_ALIASES),
}


class UnitState:
    def __init__(self, unit):
        self.unit = unit
        self.power: int | None = None
        self.mode: int | None = None
        self.fan: int | None = None
        self.last_ok: float = 0.0
        self.next_poll: float = 0.0
        self.failures: int = 0
        self.rotation: int = 0
        self.busy: bool = False


def topics(base: str, key: str) -> dict[str, str]:
    return {
        "power": f"{base}/{key}/power",
        "mode": f"{base}/{key}/mode",
        "fan": f"{base}/{key}/fan",
        "availability": f"{base}/{key}/availability",
        "set_power": f"{base}/{key}/set/power",
        "set_mode": f"{base}/{key}/set/mode",
        "set_fan": f"{base}/{key}/set/fan",
    }


def discovery_payload(unit, base: str) -> dict:
    topic = topics(base, unit.key)
    return {
        "name": None,
        "unique_id": f"{unit.key}_erv_climate",
        "modes": ["off", "fan_only"],
        "mode_state_topic": topic["power"],
        "mode_state_template": "{{ 'fan_only' if value == 'ON' else 'off' }}",
        "mode_command_topic": topic["set_power"],
        "mode_command_template": "{{ 'ON' if value == 'fan_only' else 'OFF' }}",
        "preset_modes": ["全熱換氣", "普通換氣"],
        "preset_mode_state_topic": topic["mode"],
        "preset_mode_command_topic": topic["set_mode"],
        "fan_modes": ["弱", "強"],
        "fan_mode_state_topic": topic["fan"],
        "fan_mode_command_topic": topic["set_fan"],
        "availability_topic": topic["availability"],
        "payload_available": "online",
        "payload_not_available": "offline",
        "device": {
            "identifiers": [f"{unit.key}_erv"],
            "name": f"{unit.name}（區網）",
            "manufacturer": "Panasonic",
            "model": "FY-25ZY1W + CZ-T012",
        },
    }


class Agent:
    def __init__(self, cfg: config_module.AgentConfig):
        self.cfg = cfg
        self.units = [UnitState(unit) for unit in cfg.units]
        self.mqtt = MqttClient(
            cfg.mqtt.host,
            cfg.mqtt.port,
            cfg.mqtt.username,
            cfg.mqtt.password,
            client_id=cfg.mqtt.client_id,
        )
        self.clients = {
            state.unit.key: SaanetClient(state.unit.host, state.unit.port, cfg.request_timeout)
            for state in self.units
        }
        self.running = True

    # -- MQTT helpers -------------------------------------------------
    def publish_discovery(self) -> None:
        for state in self.units:
            topic = CLIMATE_DISCOVERY.format(key=state.unit.key)
            payload = json.dumps(discovery_payload(state.unit, self.cfg.mqtt.base_topic),
                                 ensure_ascii=False)
            self.mqtt.publish(topic, payload, retain=True)
            LOG.info("discovery published for %s", state.unit.key)

    def subscribe(self) -> None:
        filters = []
        for state in self.units:
            topic = topics(self.cfg.mqtt.base_topic, state.unit.key)
            filters.extend([topic["set_power"], topic["set_mode"], topic["set_fan"]])
        self.mqtt.subscribe(filters)
        LOG.info("subscribed to %d command topics", len(filters))

    def publish_state(self, state: UnitState) -> None:
        topic = topics(self.cfg.mqtt.base_topic, state.unit.key)
        if state.power is not None:
            self.mqtt.publish(topic["power"], "ON" if state.power else "OFF", retain=True)
        if state.mode is not None:
            self.mqtt.publish(topic["mode"], MODE_VALUES.get(state.mode, str(state.mode)), retain=True)
        if state.fan is not None:
            self.mqtt.publish(topic["fan"], FAN_VALUES.get(state.fan, str(state.fan)), retain=True)
        online = (time.time() - state.last_ok) < self.cfg.offline_after
        self.mqtt.publish(topic["availability"], "online" if online else "offline", retain=True)

    # -- device IO ----------------------------------------------------
    def read_field(self, state: UnitState, field: str) -> bool:
        service = {"power": SERVICE_POWER, "mode": SERVICE_MODE, "fan": SERVICE_FAN}[field]
        client = self.clients[state.unit.key]
        for attempt in range(2):
            try:
                value, status, raw = client.read(service)
            except (OSError, SaanetError) as err:
                LOG.debug("%s %s read error (try %d): %s", state.unit.key, field, attempt + 1, err)
                if attempt:
                    return False
                time.sleep(3)
                continue
            LOG.debug("%s %s -> %s (%s) raw=%s", state.unit.key, field, value, status, raw)
            if status == "ok":
                setattr(state, field, value)
                return True
            if attempt == 0:
                time.sleep(3)
        return False

    def poll(self, state: UnitState) -> None:
        ok = 0
        plan = ["power", "mode", "fan"]
        for index, field in enumerate(plan):
            if index:
                time.sleep(self.cfg.service_gap)
            try:
                if self.read_field(state, field):
                    ok += 1
            except (OSError, SaanetError) as err:
                LOG.warning("%s read %s failed: %s", state.unit.key, field, err)
        if ok:
            state.last_ok = time.time()
            state.failures = 0
            state.next_poll = time.time() + (self.cfg.poll_interval if ok == len(plan)
                                             else self.cfg.retry_interval)
            LOG.info("%s poll %d/%d power=%s mode=%s fan=%s", state.unit.key, ok, len(plan),
                     state.power, state.mode, state.fan)
            self.publish_state(state)
        else:
            state.failures += 1
            state.next_poll = time.time() + min(1800, 300 * state.failures)
            if time.time() - state.last_ok > self.cfg.offline_after:
                self.publish_state(state)

    def handle_command(self, state: UnitState, field: str, payload: str) -> None:
        service, aliases = COMMANDS[field]
        value = aliases.get(payload.strip())
        if value is None:
            LOG.warning("%s: unknown %s value %r", state.unit.key, field, payload)
            return
        client = self.clients[state.unit.key]
        LOG.info("%s: set %s=%s", state.unit.key, field, value)
        try:
            ack, raw = client.write(service, value)
        except (OSError, SaanetError) as err:
            LOG.error("%s write %s failed: %s", state.unit.key, field, err)
            return
        if not ack:
            LOG.error("%s write %s not acknowledged (raw=%s)", state.unit.key, field, raw)
            return
        time.sleep(1.5)
        try:
            if self.read_field(state, field):
                self.publish_state(state)
            else:
                state.next_poll = time.time() + 60
        except (OSError, SaanetError) as err:
            # 不發布未驗證的值；一分鐘後重新讀取對帳
            LOG.warning("%s verify %s failed: %s", state.unit.key, field, err)
            state.next_poll = time.time() + 60

    # -- main loop ----------------------------------------------------
    def run(self) -> int:
        signal.signal(signal.SIGTERM, self._stop)
        signal.signal(signal.SIGINT, self._stop)
        while self.running:
            try:
                self.mqtt.connect()
                self.publish_discovery()
                for state in self.units:
                    if not state.last_ok:
                        self.mqtt.publish(
                            topics(self.cfg.mqtt.base_topic, state.unit.key)["availability"],
                            "offline", retain=True)
                self.subscribe()
                self.serve()
            except Exception as err:  # noqa: BLE001
                LOG.error("connection lost: %s", err)
                self.mqtt.close()
                for _ in range(10):
                    if not self.running:
                        return 0
                    time.sleep(1)
        return 0

    def serve(self) -> None:
        for state in self.units:
            state.next_poll = 0.0
        poller = threading.Thread(target=self._poll_loop, name="poller", daemon=True)
        poller.start()
        while self.running:
            for topic, payload in self.mqtt.poll(timeout=1.0):
                self.dispatch(topic, payload.decode("utf-8", "replace"))
            time.sleep(0.05)

    def _poll_loop(self) -> None:
        while self.running:
            now = time.time()
            for state in self.units:
                if now >= state.next_poll and not state.busy:
                    state.busy = True
                    state.next_poll = now + 60  # 先佔位，poll 結束會覆寫
                    threading.Thread(target=self._poll_worker, args=(state,),
                                     name=f"poll-{state.unit.key}", daemon=True).start()
            time.sleep(1.0)

    def _poll_worker(self, state: UnitState) -> None:
        try:
            self.poll(state)
        except Exception as err:  # noqa: BLE001
            LOG.error("%s poll crashed: %s", state.unit.key, err)
            state.next_poll = time.time() + 300
        finally:
            state.busy = False

    def dispatch(self, topic: str, payload: str) -> None:
        for state in self.units:
            unit_topics = topics(self.cfg.mqtt.base_topic, state.unit.key)
            for field in ("power", "mode", "fan"):
                if topic == unit_topics[f"set_{field}"]:
                    self.handle_command(state, field, payload)
                    return
        LOG.debug("unhandled topic %s", topic)

    def _stop(self, signum, frame):  # noqa: ARG002
        LOG.info("stopping on signal %s", signum)
        self.running = False


def main() -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    path = sys.argv[1] if len(sys.argv) > 1 else None
    cfg = config_module.load(path)
    return Agent(cfg).run()
