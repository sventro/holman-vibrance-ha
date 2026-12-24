"""Light platform for Holman iGardener Vibrance (WW / RGB)."""
from __future__ import annotations
from .const import DOMAIN, address_slug, device_info, entity_name
from .protocol import VARIANT_WW
from homeassistant.components.light import LightEntity, ColorMode, ATTR_BRIGHTNESS, ATTR_RGB_COLOR
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import HomeAssistantError

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback):
    add([HolmanLight(hass.data[DOMAIN][entry.entry_id], entry.data[CONF_ADDRESS])])

class HolmanLight(LightEntity):
    _attr_color_mode = ColorMode.RGB
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_assumed_state = True
    _attr_should_poll = False
    _attr_name = "Holman iGardener"
    _attr_icon = "mdi:led-strip-variant"

    def __init__(self, device, address):
        self._device = device
        self._attr_unique_id = address_slug(address)
        self._attr_device_info = device_info(address, device.variant)
        self._attr_name = entity_name(device.variant)
        if device.variant == VARIANT_WW:
            # The warm-white controller has no colour channel.
            self._attr_color_mode = ColorMode.BRIGHTNESS
            self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}

    @property
    def available(self) -> bool:
        return self._device.reachable

    @property
    def is_on(self): return self._device.on
    @property
    def brightness(self): return self._device.level

    @property
    def rgb_color(self):
        if self._device.variant == VARIANT_WW:
            return None
        return self._device.rgb

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._device.add_listener(self.async_write_ha_state))

    async def async_turn_on(self, **kwargs):
        level = kwargs.get(ATTR_BRIGHTNESS, self._device.level if self._device.level else 255)
        rgb = None
        if self._device.variant != VARIANT_WW:
            rgb = kwargs.get(ATTR_RGB_COLOR, self._device.rgb)
        try:
            await self._device.turn_on(rgb=rgb, level=level)
        except Exception as exc:
            raise HomeAssistantError(f"Holman turn_on failed: {exc}") from exc
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        try:
            await self._device.turn_off()
        except Exception as exc:
            raise HomeAssistantError(f"Holman turn_off failed: {exc}") from exc
        self.async_write_ha_state()
