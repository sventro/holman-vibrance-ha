"""Protocol frame tests for both controller variants. No radio, no HA."""
from __future__ import annotations

from datetime import datetime

from custom_components.holman_vibrance.protocol import (
    DEFAULT_VARIANT,
    DEVICE_NAME_RGB,
    DEVICE_NAME_WW,
    SERVICE_UUID,
    VARIANT_RGB,
    VARIANT_WW,
    control_frame,
    identify_frame,
    init_slot_frames,
    is_identify_response,
    off_frame,
    parse_frame,
    reconnect_init_frames,
    set_time_frame,
    variant_from_name,
)

# The RGB control frame matches the bytes proven on a Vibrance_RGB unit.
RGB_ON_FULL = "002e00027f1200173b00ff00000000006400ff00"
# The WW control frame matches danward79/holman-ble-mqtt-gateway build_payload.
WW_ON_FULL = "002e0000000000173b00ff00000000006400ff00"


def test_variant_from_name():
    assert variant_from_name("Vibrance_RGB") == VARIANT_RGB
    assert variant_from_name("Vibrance_WW") == VARIANT_WW
    assert variant_from_name("SomethingElse") is None
    assert variant_from_name(None) is None
    assert variant_from_name("Vibrance_WW ") == VARIANT_WW


def test_rgb_control_frame_golden():
    assert control_frame((255, 0, 0), 255, variant=VARIANT_RGB).hex() == RGB_ON_FULL
    assert control_frame((255, 0, 0), 255).hex() == RGB_ON_FULL  # default variant


def test_ww_control_frame_golden():
    assert control_frame((10, 20, 30), 255, variant=VARIANT_WW).hex() == WW_ON_FULL
    # The WW variant ignores colour; only brightness changes.
    assert control_frame(level=127, variant=VARIANT_WW).hex() == WW_ON_FULL[:36] + "7f00"


def test_off_frame_per_variant():
    assert off_frame(VARIANT_RGB).hex() == "002eff" + "00" * 17
    assert off_frame("RGB") == bytes.fromhex("002eff" + "00" * 17)
    ww_off = off_frame(VARIANT_WW)
    assert len(ww_off) == 20
    assert ww_off.hex() == WW_ON_FULL[:36] + "0000"
    assert off_frame().hex() == off_frame(VARIANT_RGB).hex()


def test_identify_frame_and_response():
    assert identify_frame().hex() == "001f" + "00" * 18
    reply = bytes.fromhex("001f01" + "00" * 11 + "c3dc134931df")
    assert is_identify_response(reply) is True
    assert is_identify_response(identify_frame()) is False
    parsed = parse_frame(reply)
    assert parsed["identify_response"] is True


def test_set_time_frame_encodes_local_time():
    frame = set_time_frame(datetime(2026, 12, 24, 21, 5, 7))
    assert frame.hex() == "0024" + "07ea" + "0c" + "18" + "15" + "05" + "07" + "00" * 11


def test_init_slots_and_reconnect_frames_per_variant():
    when = datetime(2026, 1, 2, 3, 4, 5)
    for variant, header in ((VARIANT_RGB, "027f1200173b00"), (VARIANT_WW, "00000000173b00")):
        slots = init_slot_frames(rgb=(255, 0, 0), level=255, variant=variant)
        assert len(slots) == 4
        assert [f[2] for f in slots] == [0, 1, 2, 3]
        assert all(f[1] == 0x2D for f in slots)
        assert all(f[3:10].hex() == header for f in slots)
        frames = reconnect_init_frames(when, (255, 0, 0), 255, variant=variant)
        assert len(frames) == 6
        assert frames[0] == set_time_frame(when)
        assert frames[1][1] == 0x22
        assert frames[2:] == slots


def test_parse_frame_control_and_off():
    assert parse_frame(control_frame(level=255, variant=VARIANT_WW))["level"] == 255
    off = parse_frame(bytes.fromhex("002eff" + "00" * 17))
    assert off["off"] is True
    assert parse_frame(b"short")["length"] == 5


def test_device_names_and_uuids():
    assert DEVICE_NAME_RGB == "Vibrance_RGB"
    assert DEVICE_NAME_WW == "Vibrance_WW"
    assert SERVICE_UUID == "a876f000-7f10-4d70-b606-7df77c3eee0c"
    assert DEFAULT_VARIANT == "RGB"
