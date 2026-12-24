# Holman iGardener Vibrance (WW & RGB) for Home Assistant

A custom Home Assistant integration that controls Holman iGardener garden
light controllers that advertise over Bluetooth LE as `Vibrance_WW` (warm
white) or `Vibrance_RGB` (RGB), locally, with no cloud and no phone app.

It provides a `light` entity with on/off and brightness (RGB colour too on
the `Vibrance_RGB` variant). If the controller stops answering for several
minutes the light becomes unavailable so automations can see the outage. A
diagnostic connectivity sensor on the same device reports the same
reachability.

The controller variant is detected from the advertised Bluetooth name, so
both controller types can be added to the same Home Assistant install.

> **Disclaimer:** This project is an independent, community-made integration.
> It is not affiliated with, endorsed by, or supported by Holman Industries.
> "Holman" and "iGardener" are trademarks of their respective owners and are
> used here only to identify compatible hardware. Use at your own risk.

> **Tested on one controller per variant only.** The `Vibrance_RGB` protocol
> was worked out by the upstream `holman-igardener-ha` project on one
> controller; the `Vibrance_WW` frame details come from the
> `holman-ble-mqtt-gateway` project and one controller. Some frames (for
> example the session frame) may be device-specific. Please open an issue
> with your results, whether it works or not.

## Supported hardware

- Holman iGardener warm-white light controllers that advertise as
  `Vibrance_WW`
- Holman iGardener RGB light controllers that advertise as `Vibrance_RGB`
  (service UUID `a876f000-7f10-4d70-b606-7df77c3eee0c`)

Other Holman products (tap timers, etc.) are not supported.

## Requirements

- Home Assistant 2024.8 or newer with the Bluetooth integration set up.
- A Bluetooth adapter that can make **active connections** to the
  controller. An [ESPHome Bluetooth proxy](#esphome-bluetooth-proxy-recommended)
  is strongly recommended.

<!-- ha-marketplace:exclude-start -->
## Installation (Marketplace)

1. In the Home Assistant **Marketplace**, add
   `https://github.com/sventro/holman-vibrance-ha` as a custom repository
   (category **Integration**).
2. Install **Holman iGardener Vibrance (WW & RGB)** and restart Home
   Assistant.

### Manual

1. Copy `custom_components/holman_vibrance` into your Home Assistant
   `config/custom_components/` directory.
2. Restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Setup

1. Close the Holman phone app (or turn off Bluetooth on the phone) - the
   controller accepts only one connection.
2. Power-cycle the controller so it advertises.
3. Home Assistant should discover it automatically (**Settings -> Devices &
   services**). Otherwise click **Add integration**, search for
   *Holman iGardener Vibrance* and pick the discovered device.

## ESPHome Bluetooth proxy (recommended)

Some onboard Bluetooth adapters cannot connect to this controller at all (for
example a Realtek `13d3:3558` adapter on HAOS with kernel 6.18 was seen to
fail). An ESP32 running ESPHome as an active Bluetooth proxy, placed within
range of the controller, works reliably.

```yaml
esphome:
  name: garden-bt-proxy
  friendly_name: Garden BT Proxy

esp32:
  board: esp32dev
  framework:
    type: esp-idf

logger:

api:
  encryption:
    key: !secret api_encryption_key

ota:
  - platform: esphome
    password: !secret ota_password

wifi:
  ssid: !secret wifi_ssid
  password: !secret wifi_password

esp32_ble_tracker:
  scan_parameters:
    active: true

bluetooth_proxy:
  active: true
```

The integration prefers a proxy connection over a local `hciN` adapter when
both can see the controller.

## How it works / limitations

- **Single connection:** the controller accepts one BLE connection at a time.
  While Home Assistant holds the connection the phone app cannot connect, and
  vice versa.
- **Persistent connection:** the controller only advertises briefly after
  power-on or a disconnect, and the protocol has no disconnect command. The
  integration keeps the connection open and sends a small keepalive (a
  time-sync frame) every 240 seconds. On Home Assistant shutdown, or when the
  config entry is reloaded, it waits for the Bluetooth client to disconnect
  so the controller can advertise again. The first connection after startup
  waits about 25 seconds. A dropped link is retried once a few seconds later.
  Failed attempts then wait 30 seconds, 60 seconds, 120 seconds and 3 minutes.
  Advertisements do not start extra connections. If the controller stays
  unreachable for about 15 minutes, Home Assistant raises a repair issue that
  asks for a power-cycle. The issue clears when the link returns.
- **Unavailable when it is really down:** the same outage clock starts when
  a held link drops or the first connection attempt begins. It does not
  start during the startup delay, so a restart does not flash the light
  unavailable. If reconnect and keepalive attempts then keep failing for
  5 minutes (`UNAVAILABLE_AFTER_S` in
  `custom_components/holman_vibrance/recovery.py`), the light becomes
  unavailable and a warning is logged. The next successful connection marks
  it available again and logs an info line. A short proxy blip recovers
  inside that window. Retries continue either way. A link that still looks
  open is only checked by the 240-second keepalive, so that is how soon a
  hung-but-still-connected controller can start the clock.
- **Connectivity sensor:** diagnostic binary sensor
  `binary_sensor.holman_igardener_*_connectivity`. It stays available. It is
  on while the light is available, including startup and short drops, and
  off when the light is unavailable.
- **Assumed state:** the controller does not report its state, so while the
  light is available it shows the last state Home Assistant set. Changes
  made in the phone app or by the controller's own schedules are not
  reflected. Coming back from unavailable shows that last commanded state
  again; it is not a fresh read from the controller.
- **Variants:** on `Vibrance_RGB` the light supports RGB colour; on
  `Vibrance_WW` it supports brightness only. Colours may not exactly match
  what the phone app shows for the same setting.
- Only plain colour/brightness/on/off is supported; scenes, effects and
  schedules from the app are not.


## Two ways to run it

- **Home Assistant integration** (this `custom_components/holman_vibrance`):
  Home Assistant talks to the controller over its own Bluetooth integration —
  a local adapter on the HA host, or an ESPHome/Shelly Bluetooth proxy.
- **MQTT bridge daemon** (`daemon/`): for a Linux/BlueZ host (for example a
  Raspberry Pi) placed near the controller. It publishes a Home Assistant
  MQTT light entity and shares the same protocol frames. See
  [daemon/README.md](daemon/README.md).

## Protocol notes

See [docs/protocol.md](docs/protocol.md). Short version: the controller
exposes one custom GATT service with a write characteristic and a notify
characteristic; all frames are 20 bytes. After connecting, the host writes an
identify frame (`0x1F`), then a time/session/init sequence, then a control
frame (`0x2E`) that carries brightness (and colour on the RGB variant).

## Credits

This integration is built on the protocol knowledge of two community
projects, both MIT licensed:

- [gwaterhouse/holman-igardener-ha](https://github.com/gwaterhouse/holman-igardener-ha) -
  the `Vibrance_RGB` protocol, the persistent-connection design, the identify
  handshake and the recovery logic this integration is forked from.
- [danward79/holman-ble-mqtt-gateway](https://github.com/danward79/holman-ble-mqtt-gateway) -
  the `Vibrance_WW` control frame layout and the brightness-0 OFF behaviour
  for that variant.

## License

[MIT](LICENSE)
