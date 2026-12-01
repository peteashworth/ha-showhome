"""On/off, brightness (the app's 5 levels) and effect (the app's 10 modes + its 3 shows) for each set."""
from __future__ import annotations

import math
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS, ATTR_EFFECT, ATTR_RGB_COLOR, ColorMode, LightEntity, LightEntityFeature)
from homeassistant.core import HomeAssistant, callback
import datetime as dt

import voluptuous as vol

from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util
from homeassistant.helpers.restore_state import RestoreEntity

from . import ShowHomeConfigEntry
from . import protocol as P
from . import tree as T
from .const import SIGNAL_NEW_SET, SIGNAL_NEW_TREE
from .entity import ShowHomeEntity, TreeEntity
from .mesh import LightSet
from .tree_device import TreeDevice


async def async_setup_entry(hass: HomeAssistant, entry: ShowHomeConfigEntry,
                            add: AddEntitiesCallback) -> None:
    mesh = entry.runtime_data.mesh
    add([ShowHomeLight(mesh, P.BROADCAST)] + [ShowHomeLight(mesh, i) for i in mesh.sets])

    @callback
    def new_set(s: LightSet) -> None:
        add([ShowHomeLight(mesh, s.mesh_id)])

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_SET.format(entry.entry_id), new_set))

    entity_platform.async_get_current_platform().async_register_entity_service(
        "countdown", {
            vol.Optional("days_left"): vol.All(int, vol.Range(0, 366)),
            vol.Optional("target_date"): cv.date,
            vol.Optional("days", default=24): vol.All(int, vol.Range(1, 60)),
            vol.Optional("hold_minutes", default=5): vol.All(vol.Coerce(float), vol.Range(0, 120)),
            vol.Optional("media_player"): cv.entity_id,
        }, "async_countdown")
    entity_platform.async_get_current_platform().async_register_entity_service(
        "tree_show", {
            vol.Required("show"): vol.In(["shimmer", "glow", "sparkle", "champion", "goodbye"]),
            vol.Optional("colors"): [vol.All(vol.ExactSequence([int, int, int]))],
            vol.Optional("seconds"): vol.All(vol.Coerce(float), vol.Range(0.5, 120)),
        }, "async_tree_show")
    add([TreeLight(dev) for dev in entry.runtime_data.trees.values()])
    @callback
    def new_tree(dev: TreeDevice) -> None:
        add([TreeLight(dev)])

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_TREE.format(entry.entry_id), new_tree))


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
    _attr_effect_list = P.MODES + P.SHOW_MODES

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
        elif e in P.SHOW_MODES:
            st.show_slot = P.SHOW_MODES.index(e) + 1

    @property
    def is_on(self) -> bool:
        return self.st.on

    @property
    def brightness(self) -> int:
        return to_brightness(self.st.bright)

    @property
    def effect(self) -> str | None:
        st = self.st
        return P.SHOW_MODES[st.show_slot - 1] if st.show_slot else P.MODES[st.mode]

    async def async_turn_on(self, **kwargs: Any) -> None:
        if (e := kwargs.get(ATTR_EFFECT)) in P.SHOW_MODES:
            slot = P.SHOW_MODES.index(e) + 1
            await self.mesh.show(self.dest, slot, self.st.show_themes[slot - 1])
        elif ATTR_BRIGHTNESS in kwargs or ATTR_EFFECT in kwargs:
            mode = P.MODES.index(kwargs[ATTR_EFFECT]) if kwargs.get(ATTR_EFFECT) in P.MODES else None
            bright = to_level(kwargs[ATTR_BRIGHTNESS]) if ATTR_BRIGHTNESS in kwargs else None
            await self.mesh.style(self.dest, mode=mode, bright=bright)
        else:
            await self.mesh.power(self.dest, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.mesh.power(self.dest, False)


class TreeLight(TreeEntity, LightEntity):
    """A Wi-Fi tree: on/off, brightness, effect, and one colour (palettes are a separate select)."""

    _attr_name = None
    _attr_color_mode = ColorMode.RGB
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = [e.name for e in T.EFFECTS]

    def __init__(self, dev: TreeDevice) -> None:
        super().__init__(dev, "light")

    @property
    def _st(self) -> T.TreeState:
        return self.dev.state

    @property
    def is_on(self) -> bool:
        return self._st.on

    @property
    def effect(self) -> str | None:
        fx = T.EFFECT_BY_MODE.get(self._st.mode)
        return fx.name if fx else None  # e.g. a custom effect made in the app

    @property
    def brightness(self) -> int:
        return to_brightness(self._st.bright.get(self._st.mode, P.BRIGHT_LEVELS - 1))

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        cols = self._st.colors.get(self._st.mode)
        if not cols:
            return None
        return tuple(min(255, round(c * 255 / T.COLOR_MAX)) for c in cols[0])

    async def async_turn_on(self, **kwargs: Any) -> None:
        kw: dict[str, Any] = {}
        mode = None
        if (name := kwargs.get(ATTR_EFFECT)) in T.EFFECT_BY_NAME:
            mode = T.EFFECT_BY_NAME[name].mode
        if ATTR_BRIGHTNESS in kwargs:
            kw["bright"] = to_level(kwargs[ATTR_BRIGHTNESS])
        if ATTR_RGB_COLOR in kwargs:
            kw["colors"] = [tuple(round(c * T.COLOR_MAX / 255) for c in kwargs[ATTR_RGB_COLOR])]
        if mode is None and not kw:
            await self.dev.power(True)
        else:
            await self.dev.set_mode(mode, **kw)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.dev.power(False)

    async def async_countdown(self, days: int = 24, hold_minutes: float = 5,
                              days_left: int | None = None, target_date: dt.date | None = None,
                              media_player: str | None = None) -> None:
        """The countdown show: one band of the tree per day, filling up to the target (Christmas Eve)."""
        if days_left is None:
            today = dt_util.now().date()
            target = target_date or dt.date(today.year, 12, 24)
            days_left = (target - today).days
        if days_left < 0:
            return  # the day has passed
        self.dev.start_countdown(days_left, days, hold_minutes, media_player)

    async def async_tree_show(self, show: str, colors: list | None = None, seconds: float | None = None) -> None:
        """A short show for games and moments; the tree goes back to its effect afterwards."""
        self.dev.start_show(show, [tuple(c) for c in colors] if colors else None, seconds)
