"""On/off, brightness (the app's 5 levels) and effect (the app's 10 modes) for each set."""
from __future__ import annotations

import math
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS, ATTR_EFFECT, ColorMode, LightEntity, LightEntityFeature)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import ShowHomeConfigEntry
from . import protocol as P
from .const import SIGNAL_NEW_SET
from .entity import ShowHomeEntity
from .mesh import LightSet


async def async_setup_entry(hass: HomeAssistant, entry: ShowHomeConfigEntry,
                            add: AddEntitiesCallback) -> None:
    mesh = entry.runtime_data
    add([ShowHomeLight(mesh, P.BROADCAST)] + [ShowHomeLight(mesh, i) for i in mesh.sets])

    @callback
    def new_set(s: LightSet) -> None:
        add([ShowHomeLight(mesh, s.mesh_id)])

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_SET.format(entry.entry_id), new_set))


def to_level(brightness: int) -> int:
    """HA brightness 1-255 -> level index 0-4."""
    return max(0, min(P.BRIGHT_LEVELS - 1, math.ceil(brightness * P.BRIGHT_LEVELS / 255) - 1))


def to_brightness(level: int) -> int:
    return round((level + 1) * 255 / P.BRIGHT_LEVELS)


class ShowHomeLight(ShowHomeEntity, LightEntity, RestoreEntity):
    _attr_name = None  # the device name is the light's name
    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = P.MODES

    def __init__(self, mesh, dest: int) -> None:
        super().__init__(mesh, dest, "light")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is None:
            return
        st = self.st
        st.on = last.state == "on"
        if (b := last.attributes.get(ATTR_BRIGHTNESS)) is not None:
            st.bright = to_level(b)
        if (e := last.attributes.get(ATTR_EFFECT)) in P.MODES:
            st.mode = P.MODES.index(e)

    @property
    def is_on(self) -> bool:
        return self.st.on

    @property
    def brightness(self) -> int:
        return to_brightness(self.st.bright)

    @property
    def effect(self) -> str | None:
        return None if self.st.show_slot else P.MODES[self.st.mode]

    async def async_turn_on(self, **kwargs: Any) -> None:
        if ATTR_BRIGHTNESS in kwargs or ATTR_EFFECT in kwargs:
            mode = P.MODES.index(kwargs[ATTR_EFFECT]) if kwargs.get(ATTR_EFFECT) in P.MODES else None
            bright = to_level(kwargs[ATTR_BRIGHTNESS]) if ATTR_BRIGHTNESS in kwargs else None
            await self.mesh.style(self.dest, mode=mode, bright=bright)
        else:
            await self.mesh.power(self.dest, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.mesh.power(self.dest, False)
