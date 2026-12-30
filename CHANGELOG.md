# Changelog

## 0.4.2

- Daemon: persistent BLE link. The scan/connect/handshake sequence runs once;
  each command is then a single GATT write instead of a fresh scan + connect +
  handshake (about 20 s on a marginal link). The link is refreshed with the
  `0x24` set-time frame every `HOLMAN_KEEPALIVE` seconds (default 240) and the
  command path reconnects automatically if the link drops.

## 0.4.1

- Add `daemon/`: a standalone BLE -> MQTT bridge for a Linux/BlueZ host
  (for example a Raspberry Pi near the controller). It loads the frame
  builders from `custom_components/holman_vibrance/protocol.py` so both
  paths share one protocol implementation, and uses the same identify
  handshake and init sequence as the integration.

## 0.4.0

- Renamed the integration to Holman iGardener Vibrance and added support for
  the warm-white `Vibrance_WW` variant alongside `Vibrance_RGB`. The variant
  is detected from the advertised Bluetooth name.
- Protocol: per-variant control-frame header; the WW variant has no colour
  channel (fixed `FF 00 00`) and uses a brightness-0 frame for OFF because
  the dedicated `00 2E FF` frame returns a GATT error on that controller.
- The light exposes colour only on the RGB variant.
- Credited the two upstream projects the protocol knowledge comes from
  (see README).

## 0.3.0

- Mark the light unavailable when reconnect and keepalive attempts keep
  failing for 5 minutes (`UNAVAILABLE_AFTER_S`). It becomes available again
  on the next successful connection.
- Log a warning when the light goes unavailable and an info line when
  communication returns.
- Add a diagnostic connectivity binary sensor,
  `binary_sensor.holman_igardener_rgb_connectivity`. It uses the same
  outage rule and stays available, turning off when the light is
  unavailable.
- The startup delay does not start the outage clock, so a restart does not
  flash the light unavailable. A brief proxy blip stays inside the window.

## 0.2.1

- Hold the BLE link open, with a 240-second keepalive, and recover it after
  Home Assistant restarts. Back off between failed attempts, and raise a
  repair issue if the controller stays unreachable for about 15 minutes.

## 0.2.0

- Initial release.
