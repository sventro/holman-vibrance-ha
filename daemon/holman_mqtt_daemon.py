#!/usr/bin/env python3
"""Holman iGardener Vibrance BLE -> MQTT bridge daemon.

Runs on a Linux host with BlueZ (e.g. a Raspberry Pi near the controller) and
publishes a Home Assistant MQTT light entity (auto-discovery). The protocol
frames are loaded from the Home Assistant integration in
custom_components/holman_vibrance/protocol.py so both paths share one copy.

Configuration is read from the environment (see daemon/README.md):

  HOLMAN_MAC       controller Bluetooth address (required)
  HOLMAN_VARIANT   WW or RGB (default WW)
  MQTT_HOST        broker host (default 127.0.0.1)
  MQTT_PORT        broker port (default 1883)
  MQTT_USER        broker username
  MQTT_PASS        broker password
  MQTT_TOPIC       topic prefix (default homeassistant/light/garden_lights)
  HOLMAN_NAME      entity/device name (default Garden Lights)
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import pathlib
import random
import sys
from datetime import datetime

from bleak import BleakClient, BleakScanner
from paho.mqtt import client as mqtt_client

_HERE = pathlib.Path(__file__).resolve().parent
_PROTOCOL_PATH = _HERE.parent / "custom_components" / "holman_vibrance" / "protocol.py"


def _load_protocol():
    spec = importlib.util.spec_from_file_location("holman_vibrance_protocol", _PROTOCOL_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


protocol = _load_protocol()

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
BLE_MAC = os.environ.get("HOLMAN_MAC", "").upper()
VARIANT = os.environ.get("HOLMAN_VARIANT", protocol.VARIANT_WW).upper()
if VARIANT not in (protocol.VARIANT_WW, protocol.VARIANT_RGB):
    VARIANT = protocol.DEFAULT_VARIANT

MQTT_BROKER_IP = os.environ.get("MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USER = os.environ.get("MQTT_USER", "")
MQTT_PASS = os.environ.get("MQTT_PASS", "")

MQTT_TOPIC = os.environ.get("MQTT_TOPIC", "homeassistant/light/garden_lights")
DISCOVERY_TOPIC = f"{MQTT_TOPIC}/config"
COMMAND_TOPIC = f"{MQTT_TOPIC}/set"
STATE_TOPIC = f"{MQTT_TOPIC}/state"
STATUS_TOPIC = "homeassistant/status"

ENTITY_NAME = os.environ.get("HOLMAN_NAME", "Garden Lights")
DEVICE_NAME = os.environ.get("HOLMAN_DEVICE_NAME", "Holman Garden Lights")
MODEL_NAME = (
    "iGardener RGB (Vibrance_RGB)" if VARIANT == protocol.VARIANT_RGB
    else "iGardener Warm White (Vibrance_WW)"
)

# Radio timing. The controller needs a moment after wake before its GATT
# server accepts connections (measured ~45 s after a full power cycle on the
# WW controller; a link at -90 dBm fails about half its attempts).
BLE_SCAN_TIMEOUT = float(os.environ.get("HOLMAN_SCAN_TIMEOUT", "7.0"))
# BlueZ adapter to scan/connect on (e.g. "hci1" for the USB dongle). Empty =
# Bleak's default, which is "the first powered adapter" and can change across
# reboots when there is more than one radio.
BLE_ADAPTER = os.environ.get("HOLMAN_ADAPTER", "").strip() or None
BLE_CONN_TIMEOUT = float(os.environ.get("HOLMAN_CONN_TIMEOUT", "10.0"))
BLE_MAX_ATTEMPTS = int(os.environ.get("HOLMAN_MAX_ATTEMPTS", "5"))
BLE_RETRY_DELAY = float(os.environ.get("HOLMAN_RETRY_DELAY", "45.0"))
BLE_COOLDOWN = float(os.environ.get("HOLMAN_COOLDOWN", "1.2"))
IDENTIFY_TIMEOUT_S = float(os.environ.get("HOLMAN_IDENTIFY_TIMEOUT", "5.0"))
# Persistent link: keep the GATT connection open and refresh it with the
# 0x24 set-time frame, so a command is a single write instead of a fresh
# scan + connect + handshake (about 20 s on a marginal link).
KEEPALIVE_S = float(os.environ.get("HOLMAN_KEEPALIVE", "240.0"))
MQTT_RETRY_DELAY = 15.0

# ---------------------------------------------------------------------------
# Software effects: the WW controller has no native effect frames, so the
# daemon animates brightness by sending a sequence of 0x2E control frames.
# Exposed to Home Assistant as the MQTT light's effect_list.
# ---------------------------------------------------------------------------
EFFECT_NONE = "None"
EFFECT_BREATHE = "Breathe"
EFFECT_CANDLE = "Candle"
EFFECT_LIST = [EFFECT_NONE, EFFECT_BREATHE, EFFECT_CANDLE]
# One full breathe cycle (percent), a slow up-and-down ramp.
BREATHE_LEVELS = [15, 30, 45, 60, 75, 90, 100, 90, 75, 60, 45, 30]
BREATHE_STEP_S = 0.5

# ---------------------------------------------------------------------------
# Runtime state
# ---------------------------------------------------------------------------
main_loop = None
mqtt_shared_client = None
last_known_brightness = 100
target_level = None
current_level = None
current_effect = EFFECT_NONE
effect_task = None
pre_effect_level = None


def build_frame(level: int) -> bytes:
    """ON frame at the given level, or the OFF frame at level 0."""
    if level <= 0:
        return bytes(protocol.off_frame(variant=VARIANT))
    return bytes(protocol.control_frame(level=level, variant=VARIANT))


ble_client = None
ble_lock = asyncio.Lock()


async def _drop_client():
    """Close and forget the persistent BLE client."""
    global ble_client
    client, ble_client = ble_client, None
    if client is not None:
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001 - the link is already gone
            pass


async def _open_session():
    """Scan, connect, subscribe, identify and send the init frames.

    Returns the connected BleakClient stored in ``ble_client`` or None.
    """
    global ble_client
    for attempt in range(1, BLE_MAX_ATTEMPTS + 1):
        client = None
        try:
            print(f"[BLE] Scanning for {BLE_MAC} (attempt {attempt}/{BLE_MAX_ATTEMPTS})...", flush=True)
            device = await BleakScanner.find_device_by_address(
                BLE_MAC,
                timeout=BLE_SCAN_TIMEOUT,
                **({"bluez": {"adapter": BLE_ADAPTER}} if BLE_ADAPTER else {}),
            )
            if device is None:
                print(f"[BLE WARNING] Peripheral missed scan window on attempt {attempt}.", flush=True)
                if attempt < BLE_MAX_ATTEMPTS:
                    await asyncio.sleep(BLE_RETRY_DELAY)
                    continue
                return None

            print("[BLE] Target located. Connecting...", flush=True)
            client = BleakClient(device, timeout=BLE_CONN_TIMEOUT)
            await client.connect()

            identify_reply = asyncio.Event()

            def _notify(_char, data):
                if protocol.is_identify_response(bytes(data)):
                    identify_reply.set()

            await client.start_notify(protocol.NOTIFY_UUID, _notify)
            await asyncio.sleep(0.3)
            await client.write_gatt_char(protocol.WRITE_UUID, protocol.identify_frame(), response=True)
            try:
                await asyncio.wait_for(identify_reply.wait(), timeout=IDENTIFY_TIMEOUT_S)
                print("[BLE] Identify reply received.", flush=True)
            except asyncio.TimeoutError:
                print("[BLE WARNING] Identify reply timed out - continuing.", flush=True)

            for init_frame in protocol.reconnect_init_frames(datetime.now(), variant=VARIANT):
                await client.write_gatt_char(protocol.WRITE_UUID, bytes(init_frame), response=True)

            ble_client = client
            print("[BLE] Persistent session established.", flush=True)
            return client

        except Exception as exc:  # noqa: BLE001 - a marginal link raises many types
            if client is not None:
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            print(f"[BLE WARNING] Interface friction on attempt {attempt}: {exc}", flush=True)
            if attempt < BLE_MAX_ATTEMPTS:
                await asyncio.sleep(BLE_RETRY_DELAY)
            else:
                print("[BLE ERROR] Maximum physical connection retries exhausted.", flush=True)
                return None
    return None


async def execute_ble_command(level: int) -> bool:
    """Send one command over the persistent link, reconnecting if it dropped."""
    global ble_client
    frame = build_frame(level)
    async with ble_lock:
        for attempt in range(1, BLE_MAX_ATTEMPTS + 1):
            try:
                client = ble_client
                if client is None or not client.is_connected:
                    ble_client = None
                    client = await _open_session()
                    if client is None:
                        return False

                print(f"[BLE] Dispatching state alteration instruction ({level}%)...", flush=True)
                try:
                    await client.write_gatt_char(protocol.WRITE_UUID, frame, response=True)
                except Exception as write_err:
                    # The controller often applies the frame but errors the
                    # GATT ack (seen with UNLIKELY_ERROR on the WW unit).
                    print(f"[BLE WARNING] Write ack error after dispatch ({write_err}) - assuming delivered.", flush=True)
                await asyncio.sleep(0.4)
                print("[BLE] Transaction complete.", flush=True)
                return True
            except Exception as exc:  # noqa: BLE001 - link dropped mid-command
                print(f"[BLE WARNING] Link dropped during command ({exc}) - reconnecting.", flush=True)
                await _drop_client()
        print("[BLE ERROR] Maximum physical connection retries exhausted.", flush=True)
        return False


async def ble_keepalive_loop():
    """Refresh the persistent link with the 0x24 set-time frame."""
    while True:
        await asyncio.sleep(KEEPALIVE_S)
        async with ble_lock:
            client = ble_client
            if client is None or not client.is_connected:
                continue
            try:
                await client.write_gatt_char(
                    protocol.WRITE_UUID,
                    bytes(protocol.set_time_frame(datetime.now())),
                    response=True,
                )
                print("[BLE] Keepalive time frame sent.", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"[BLE WARNING] Keepalive failed ({exc}) - closing link.", flush=True)
                await _drop_client()


async def ble_worker_loop():
    """Debounced worker: the latest requested level wins."""
    global target_level
    print("[ENGINE] Asynchronous Debounce Worker Loop fully initialized.", flush=True)
    while True:
        if target_level is not None:
            job_level = target_level
            target_level = None
            print(f"\n[WORKER] Deploying state update request: {job_level}%", flush=True)
            if not await apply_level(job_level):
                print("[WORKER] Target command execution failed permanently.", flush=True)
            await asyncio.sleep(BLE_COOLDOWN)
        await asyncio.sleep(0.05)


def _publish_state(job_level):
    """Publish the JSON state payload (state, brightness, effect)."""
    global last_known_brightness
    if job_level == 0:
        state_data = {"state": "OFF"}
    else:
        state_data = {"state": "ON", "brightness": job_level}
        last_known_brightness = job_level
    state_data["effect"] = current_effect
    if mqtt_shared_client and mqtt_shared_client.is_connected():
        mqtt_shared_client.publish(STATE_TOPIC, json.dumps(state_data), retain=True)
        print(f"[MQTT] Confirmed state synchronized to HAOS: {state_data}", flush=True)


async def apply_level(job_level: int) -> bool:
    """Send one brightness command and publish the resulting state."""
    global current_level
    ok = await execute_ble_command(job_level)
    if ok:
        current_level = job_level
        _publish_state(job_level)
    return ok


async def effect_loop(name: str):
    """Animate the brightness for a software effect until cancelled."""
    rnd = random.Random()
    level = current_level or last_known_brightness or 100
    while current_effect == name:
        if name == EFFECT_BREATHE:
            for step in BREATHE_LEVELS:
                if current_effect != name:
                    return
                await apply_level(step)
                await asyncio.sleep(BREATHE_STEP_S)
        elif name == EFFECT_CANDLE:
            level = max(35, min(100, level + rnd.uniform(-30, 30)))
            if rnd.random() < 0.2:
                level = max(15, level - rnd.uniform(20, 40))
            if current_effect != name:
                return
            await apply_level(int(level))
            await asyncio.sleep(rnd.uniform(0.5, 1.2))
        else:
            return


async def _stop_effect_task():
    global effect_task
    if effect_task is not None:
        task, effect_task = effect_task, None
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass


async def set_effect(name: str):
    """Switch the active effect (None = off) and restart the animation."""
    global current_effect, effect_task, pre_effect_level
    if name not in EFFECT_LIST:
        name = EFFECT_NONE
    if name == current_effect:
        return
    await _stop_effect_task()
    if name == EFFECT_NONE:
        current_effect = EFFECT_NONE
        print("[EFFECT] Effect cleared.", flush=True)
        restore = pre_effect_level
        pre_effect_level = None
        if restore:
            set_target_level_threadsafe(restore)
        else:
            _publish_state(current_level or last_known_brightness)
        return
    if pre_effect_level is None:
        pre_effect_level = current_level or last_known_brightness
    current_effect = name
    print(f"[EFFECT] Effect started: {name}", flush=True)
    effect_task = asyncio.create_task(effect_loop(name))


async def turn_off():
    """Turn the light off, cancelling any running effect."""
    global current_effect, pre_effect_level
    await _stop_effect_task()
    current_effect = EFFECT_NONE
    pre_effect_level = None
    set_target_level_threadsafe(0)


def set_target_level_threadsafe(level):
    global target_level
    target_level = level


def publish_discovery(client):
    payload = {
        "name": ENTITY_NAME,
        "unique_id": f"holman_vibrance_{VARIANT.lower()}_{BLE_MAC.replace(':', '').lower()}",
        "schema": "json",
        "command_topic": COMMAND_TOPIC,
        "state_topic": STATE_TOPIC,
        "brightness": True,
        "brightness_scale": 100,
        "effect": True,
        "effect_list": EFFECT_LIST,
        "device": {
            "identifiers": [f"holman_{BLE_MAC}"],
            "name": DEVICE_NAME,
            "model": MODEL_NAME,
            "manufacturer": "Holman",
        },
    }
    client.publish(DISCOVERY_TOPIC, json.dumps(payload), retain=True)
    print("[MQTT] Auto-Discovery registration profile successfully sent.", flush=True)


def on_connect(client, userdata, flags, rc, properties=None):
    if rc == 0:
        print("[MQTT] Connected & Authenticated with broker successfully!", flush=True)
        publish_discovery(client)
        client.subscribe(COMMAND_TOPIC)
        client.subscribe(STATUS_TOPIC)
    else:
        print(f"[MQTT ERROR] Authentication link failure. Code: {rc}", flush=True)


def on_disconnect(client, userdata, flags, rc, properties=None):
    print(f"\n[MQTT WARNING] Disconnected from broker (Reason Code: {rc}).", flush=True)


def on_message(client, userdata, msg):
    global main_loop, last_known_brightness
    if msg.topic == STATUS_TOPIC:
        try:
            if msg.payload.decode().strip() == "online":
                print("[MQTT] Home Assistant announced ONLINE. Re-syncing configuration...", flush=True)
                publish_discovery(client)
        except Exception as exc:  # noqa: BLE001
            print(f"[MQTT ERROR] Failed to interpret status stream: {exc}", flush=True)
        return
    try:
        data = json.loads(msg.payload.decode().strip())
        target_state = str(data.get("state", "")).upper()
        effect = data.get("effect")
        if effect is not None and effect != current_effect:
            print(f"[MQTT] Effect request: {effect}", flush=True)
            if main_loop:
                main_loop.call_soon_threadsafe(
                    lambda e=effect: asyncio.ensure_future(set_effect(e))
                )
            return
        if target_state == "OFF":
            if main_loop:
                main_loop.call_soon_threadsafe(lambda: asyncio.ensure_future(turn_off()))
            return
        if target_state == "ON" or "brightness" in data:
            level = int(data.get("brightness", last_known_brightness))
            if main_loop:
                main_loop.call_soon_threadsafe(set_target_level_threadsafe, level)
    except Exception as exc:  # noqa: BLE001
        print(f"[MQTT ERROR] Failed parsing inbound payload: {exc}", flush=True)


async def main():
    global main_loop, mqtt_shared_client
    if not BLE_MAC:
        print("HOLMAN_MAC is required", file=sys.stderr)
        raise SystemExit(2)
    main_loop = asyncio.get_running_loop()
    print("Initializing Holman Vibrance MQTT bridge...", flush=True)
    asyncio.create_task(ble_worker_loop())
    asyncio.create_task(ble_keepalive_loop())

    client = mqtt_client.Client(mqtt_client.CallbackAPIVersion.VERSION2)
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    if MQTT_USER:
        client.username_pw_set(MQTT_USER, MQTT_PASS)

    while True:
        try:
            client.connect(MQTT_BROKER_IP, MQTT_PORT, keepalive=60)
            client.loop_start()
            mqtt_shared_client = client
            break
        except Exception as exc:  # noqa: BLE001
            print(f"[MQTT INITIALIZATION WARNING] Broker unavailable: {exc}", flush=True)
            print(f"Retrying target network sweep in {MQTT_RETRY_DELAY}s...", flush=True)
            await asyncio.sleep(MQTT_RETRY_DELAY)

    while True:
        await asyncio.sleep(1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nDaemon terminated cleanly by local system host.")
        if mqtt_shared_client:
            mqtt_shared_client.loop_stop()
