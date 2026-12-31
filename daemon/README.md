# Holman Vibrance MQTT bridge daemon

This daemon is the alternative to the Home Assistant integration for setups
where the Bluetooth radio is not on the Home Assistant host or an ESPHome
proxy: for example a Raspberry Pi (BlueZ) placed near the controller.

It runs on the Linux host, connects to the controller over Bluetooth LE,
publishes a Home Assistant MQTT light entity by auto-discovery and accepts
the standard MQTT light JSON commands (`{"state": "ON", "brightness": 100}` /
`{"state": "OFF"}`).

It loads its frames from
`custom_components/holman_vibrance/protocol.py`, so the WW and RGB frame
builders are shared with the integration. The connection sequence is the same
as the integration: notify subscribe, identify (`0x1F`) + reply wait, set time
(`0x24`), session (`0x22`), init slots (`0x2D` x4), then control (`0x2E`).

## Requirements

- Linux with BlueZ and the Bluetooth adapter powered
- Python 3.10+
- `bleak` and `paho-mqtt`

```bash
pip install bleak paho-mqtt
```

## Configuration

Environment variables:

| Variable | Required | Default | Notes |
|---|---|---|---|
| `HOLMAN_MAC` | yes | | controller Bluetooth address |
| `HOLMAN_VARIANT` | no | `WW` | `WW` or `RGB` |
| `MQTT_HOST` | no | `127.0.0.1` | broker host |
| `MQTT_PORT` | no | `1883` | broker port |
| `MQTT_USER` / `MQTT_PASS` | no | | broker credentials |
| `MQTT_TOPIC` | no | `homeassistant/light/garden_lights` | discovery / state / command prefix |
| `HOLMAN_NAME` | no | `Garden Lights` | entity name |
| `HOLMAN_SCAN_TIMEOUT` | no | `7.0` | seconds per scan attempt |
| `HOLMAN_ADAPTER` | no | | BlueZ adapter for scan/connect (e.g. `hci1`); empty = Bleak default (first powered adapter) |
| `HOLMAN_RETRY_DELAY` | no | `45.0` | seconds between attempts |
| `HOLMAN_MAX_ATTEMPTS` | no | `5` | attempts per command |
| `HOLMAN_IDENTIFY_TIMEOUT` | no | `5.0` | wait for the `0x1F` reply |
| `HOLMAN_KEEPALIVE` | no | `240.0` | seconds between `0x24` set-time keepalive frames on the persistent link |

## Running

```bash
HOLMAN_MAC=DF:31:49:13:DC:C3 HOLMAN_VARIANT=WW \
MQTT_USER=sapper MQTT_PASS=secret \
python3 daemon/holman_mqtt_daemon.py
```

Or install `daemon/holman-mqtt.service` as a systemd unit (edit the
`Environment=` lines first):

```bash
sudo cp daemon/holman-mqtt.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now holman-mqtt
```

The daemon expects the repository checked out at
`/home/sapper/holman-vibrance-ha` (or change `ExecStart=`).

## Notes

- The daemon holds a **persistent BLE link**: the scan/connect/handshake
  sequence runs once, then each command is a single GATT write and the link is
  refreshed with a `0x24` set-time frame every `HOLMAN_KEEPALIVE` seconds. If
  the link drops the command path reconnects (scan + handshake) as before.
- The controller accepts only one BLE connection at a time; close the phone
  app while this daemon is in use.
- One command at a time: the worker debounces to the latest requested level.
- If the link is marginal (RSSI around -90 dBm) most attempts fail; move the
  host/antenna closer or use the ESPHome proxy route of the integration.

## Effects

The WW controller has no native effect frames, so effects are **software
animations**: the daemon sends a sequence of `0x2E` control frames and
publishes the resulting brightness on the state topic. They are exposed as the
MQTT light's `effect_list` (`None`, `Breathe`, `Candle`), so they appear in the
Home Assistant light card.

- `Breathe` — slow ramp 15% → 100% → 15% (12 steps, `0.5 s` between sends).
- `Candle` — random walk between ~15% and 100%, random 0.5–1.2 s per step.
- `None` — stops the animation and restores the brightness from before the
  effect started.
- Turning the light off also cancels the effect.

Each step is one BLE command (~0.4 s sleep + write), so animations are slow by
construction; fast strobing is not possible on this link.

