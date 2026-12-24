"""Holman iGardener Vibrance BLE protocol (Vibrance_WW and Vibrance_RGB).

Pure Python, no Home Assistant imports. The protocol was worked out by
observing Bluetooth LE traffic; see docs/protocol.md. Two independent
community projects cover the two variants (credited in the README):

  * gwaterhouse/holman-igardener-ha   -- Vibrance_RGB
  * danward79/holman-ble-mqtt-gateway -- Vibrance_WW

All frames are 20 bytes, written with response to the write characteristic.
Byte 0 is always 0x00 and byte 1 is the command.

Frame layout (control frame, command 0x2E):
  [0]     0x00
  [1]     command: 0x1F identify, 0x22 session, 0x24 set-time,
          0x2D init-slot, 0x2E control
  [2]     slot/index (0x00 for control, 0x00-0x03 for init, 0xFF = off)
  [3:10]  constant header, variant specific:
              RGB: 02 7F 12 00 17 3B 00
              WW:  00 00 00 00 17 3B 00
  [10:13] colour: R, G, B for RGB; fixed FF 00 00 on WW (no colour)
  [13:16] 00 00 00
  [16:18] 64 00 (meaning unknown)
  [18]    brightness 0x00-0xFF
  [19]    0x00

OFF: RGB uses a dedicated frame `00 2E FF` followed by 17 zero bytes
(brightness 0 is not the same as off there). On the WW controller tested
the dedicated frame returned a GATT error, so WW OFF is a brightness-0
control frame instead.
"""
from __future__ import annotations

from datetime import datetime

SERVICE_UUID = "a876f000-7f10-4d70-b606-7df77c3eee0c"
NOTIFY_UUID = "a876f003-7f10-4d70-b606-7df77c3eee0c"
WRITE_UUID = "0000f004-0000-1000-8000-00805f9b34fb"

VARIANT_RGB = "RGB"
VARIANT_WW = "WW"
DEFAULT_VARIANT = VARIANT_RGB

DEVICE_NAME_RGB = "Vibrance_RGB"
DEVICE_NAME_WW = "Vibrance_WW"
DEVICE_NAME = DEVICE_NAME_RGB  # backwards-compatible alias
SUPPORTED_NAMES = (DEVICE_NAME_RGB, DEVICE_NAME_WW)

_HEADERS = {
    VARIANT_RGB: bytes.fromhex("027f1200173b00"),  # bytes 3..9
    VARIANT_WW: bytes.fromhex("00000000173b00"),
}
# The WW variant has no colour; the red/white channel is fixed at FF.
_WW_COLOUR = bytes([255, 0, 0])
_TAIL_CONST = bytes.fromhex("6400")  # bytes 16..17

# Observed 0x22 session frame. Bytes [2:4] vary between sessions and are not
# decoded; the controller accepts this fixed value.
SESSION_FRAME = bytes.fromhex(
    "0022ba7000000000000000000000000000000000"
)


def variant_from_name(name: str | None) -> str | None:
    """Map an advertised local name to a variant key, or None if unknown."""
    if not name:
        return None
    name = name.strip()
    if name.endswith("_WW"):
        return VARIANT_WW
    if name.endswith("_RGB"):
        return VARIANT_RGB
    return None


def control_frame(
    rgb=(255, 0, 0),
    level=255,
    slot=0,
    command=0x2E,
    variant: str = DEFAULT_VARIANT,
):
    """Build a 0x2E (or 0x2D init-slot) 20-byte frame for the variant."""
    r, g, b = (max(0, min(255, int(v))) for v in rgb)
    level = max(0, min(255, int(level)))
    colour = _WW_COLOUR if variant == VARIANT_WW else bytes([r, g, b])
    return (
        bytes([0x00, command, slot & 0xFF])
        + _HEADERS.get(variant, _HEADERS[VARIANT_RGB])
        + colour
        + bytes([0, 0, 0])
        + _TAIL_CONST
        + bytes([level, 0x00])
    )


def off_frame(variant: str = DEFAULT_VARIANT):
    """The OFF frame for the variant."""
    if variant == VARIANT_WW:
        # The dedicated 00 2E FF frame errors (GATT 0x0E) on the WW unit, so
        # OFF is the normal ON template with the brightness byte set to 0.
        return control_frame(level=0, variant=variant)
    return bytes.fromhex("002eff" + "00" * 17)


def identify_frame():
    return bytes.fromhex("001f" + "00" * 18)


def session_frame():
    """Fixed 0x22 session frame (payload meaning not decoded)."""
    return SESSION_FRAME


def set_time_frame(when: datetime):
    """0x24 frame: [2:4]=year BE, [4]=month [5]=day [6]=hour [7]=min [8]=sec.

    Pass HA-local time (dt_util.now()).
    """
    return (
        bytes([0x00, 0x24])
        + when.year.to_bytes(2, "big")
        + bytes([when.month, when.day, when.hour, when.minute, when.second])
        + bytes(11)
    )


def init_slot_frames(
    rgb=(255, 0, 0), level=255, variant: str = DEFAULT_VARIANT
):
    """0x2D frames for slots 0..3, sent during connection init."""
    return [
        control_frame(rgb, level, slot=i, command=0x2D, variant=variant)
        for i in range(4)
    ]


def reconnect_init_frames(
    when: datetime,
    rgb=(255, 0, 0),
    level=255,
    variant: str = DEFAULT_VARIANT,
):
    """Frames sent after the identify reply on (re)connect.

    Caller must: subscribe notify, write identify, *wait for identify
    notify*, then write the remaining frames returned here after identify
    (time, session 0x22, 002D x4). The trailing 0x2E control/off frame is
    appended by the device layer for the actual command.
    """
    return [
        set_time_frame(when),
        session_frame(),
        *init_slot_frames(rgb, level, variant=variant),
    ]


def parse_frame(data: bytes):
    """Best-effort decode for logging / notify frames."""
    if len(data) != 20:
        return {"raw": data.hex(), "length": len(data)}
    out = {"raw": data.hex(), "command": data[1], "slot": data[2]}
    if data[1] in (0x2D, 0x2E) and data[2] != 0xFF:
        out.update(
            rgb=tuple(data[10:13]), level=data[18], header=data[3:10].hex()
        )
    if data[1] == 0x2E and data[2] == 0xFF:
        out["off"] = True
    if data[1] == 0x1F and data[2] == 0x01:
        out["identify_response"] = True
        out["mac_reversed"] = data[14:20].hex()
    if data[1] == 0x22:
        out["session_token"] = data[2:4].hex()
    if data[1] == 0x24:
        out["time"] = (
            f"{int.from_bytes(data[2:4], 'big'):04d}-"
            f"{data[4]:02d}-{data[5]:02d} "
            f"{data[6]:02d}:{data[7]:02d}:{data[8]:02d}"
        )
    return out


def is_identify_response(data: bytes) -> bool:
    """True for device notify reply to 001F (byte[2]==0x01), not our write."""
    return len(data) >= 3 and data[0] == 0x00 and data[1] == 0x1F and data[2] == 0x01
