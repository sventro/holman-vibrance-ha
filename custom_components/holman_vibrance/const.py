"""Constants for Holman iGardener Vibrance (WW / RGB)."""
from __future__ import annotations

from .protocol import VARIANT_RGB, VARIANT_WW

DOMAIN = "holman_vibrance"
CONF_FULL_INIT = "full_init"
CONF_VARIANT = "variant"
DEFAULT_VARIANT = VARIANT_RGB

MODEL_NAMES = {
    VARIANT_RGB: "iGardener RGB (Vibrance_RGB)",
    VARIANT_WW: "iGardener Warm White (Vibrance_WW)",
}
ENTITY_NAMES = {
    VARIANT_RGB: "Holman iGardener RGB",
    VARIANT_WW: "Holman iGardener Warm White",
}


def address_slug(address: str) -> str:
    """Bluetooth address without colons, lowercase. Stable unique-id base."""
    return address.replace(":", "").lower()


def entity_name(variant: str) -> str:
    return ENTITY_NAMES.get(variant, "Holman iGardener")


def device_info(address: str, variant: str = DEFAULT_VARIANT) -> dict:
    """Device registry info shared by every entity for this controller."""
    return {
        "identifiers": {(DOMAIN, address_slug(address))},
        "name": entity_name(variant),
        "manufacturer": "Holman",
        "model": MODEL_NAMES.get(variant, "iGardener"),
        "connections": {("bluetooth", address)},
    }
