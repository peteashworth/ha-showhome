"""The tree-top star in Home Assistant: send star looks through lednetwf_ble and follow the tree.

The star is another integration's light (lednetwf_ble, BLE), so looks go out as HA actions:
`lednetwf_ble.set_zones` for 30-colour animations and `light.turn_on` for built-in scenes and single
colours. Zone updates make the star flicker briefly, so a look is only sent when it changes.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later

from . import star as S
from . import tree as T

_LOG = logging.getLogger(__name__)
STAR_ENTITY = "light.tree_star"
FOLLOW_DELAY = 2.0  # seconds: let a burst of tree changes settle before the star (which flickers) follows
OFF = "off"


def _level_to_255(level: int) -> int:
    return round(255 * (max(0, min(T.LEVELS - 1, level)) + 1) / T.LEVELS)


class StarLink:
    def __init__(self, hass: HomeAssistant, entity_id: str = STAR_ENTITY, delay: float | None = None) -> None:
        self.hass, self.entity_id = hass, entity_id
        self.delay = FOLLOW_DELAY if delay is None else delay
        self.following = True
        self._tree_key: tuple | None = None
        self._target: S.Look | str | None = None  # what following the tree asks for (OFF = star off)
        self._brightness = 255
        self._show: asyncio.Task | None = None
        self._pending: CALLBACK_TYPE | None = None
        self._held = 0  # tree shows in progress: the star plays along instead of following

    @property
    def present(self) -> bool:
        return self.hass.states.get(self.entity_id) is not None

    @property
    def showing(self) -> bool:
        return self._held > 0 or (self._show is not None and not self._show.done())

    # --- following the tree -------------------------------------------------------------------------------
    @callback
    def tree_changed(self, st: T.TreeState) -> None:
        """Called on every tree update (including the 30 s poll); acts only when the tree's look changed."""
        fx = T.EFFECT_BY_MODE.get(st.mode)
        name = fx.name if fx else None
        colors = tuple(st.colors.get(st.mode, []))
        key = (st.on, name, colors, st.bright.get(st.mode))
        if key == self._tree_key:
            return
        self._tree_key = key
        if not st.on:
            self._target = OFF
        else:
            look = S.look_for_tree(name, list(colors))
            if look is None:
                return  # a drawing or app-made mode: leave the star as it is
            self._target = look
            self._brightness = _level_to_255(st.bright.get(st.mode, T.LEVELS - 1))
        if self.following and not self.showing:
            self._schedule()

    def set_following(self, on: bool) -> None:
        self.following = on
        if on and not self.showing:
            self._schedule()

    @callback
    def _schedule(self) -> None:
        if self._pending:
            self._pending()
            self._pending = None
        if not self.present:
            return
        if self.delay <= 0:
            self.hass.async_create_task(self._send_target())
            return

        @callback
        def fire(_now) -> None:
            self._pending = None
            self.hass.async_create_task(self._send_target())

        self._pending = async_call_later(self.hass, self.delay, fire)

    async def _send_target(self) -> None:
        if self._target is None or not self.following or self.showing:
            return
        if self._target == OFF:
            await self._call("light", "turn_off", {})
        else:
            await self.apply(self._target, self._brightness)

    # --- looks and shows ------------------------------------------------------------------------------------
    async def apply(self, look: S.Look, brightness: int = 255) -> None:
        if look.builtin:
            await self._call("light", "turn_on", {"effect": look.builtin, "brightness": brightness})
        elif look.rgb:
            await self._call("light", "turn_on", {"rgb_color": list(look.rgb), "brightness": brightness})
        elif look.zone_effect:
            await self._call("lednetwf_ble", "set_zones", {
                "colors": [list(c) for c in look.colors], "effect": look.zone_effect,
                "speed": look.speed, "brightness": brightness})

    async def play(self, steps: Iterable[tuple[S.Look | None, float]]) -> None:
        """Play looks one after another (a look of None keeps the previous one), then follow the tree again.

        A new show replaces one that is still playing.
        """
        me = asyncio.current_task()
        if self.showing and self._show is not me:
            self._show.cancel()
        self._show = me
        try:
            for look, seconds in steps:
                if look is not None:
                    await self.apply(look)
                if seconds:
                    await asyncio.sleep(seconds)
        finally:
            if self._show is me:
                self._show = None
                if not (me and me.cancelling()):
                    await self._send_target()

    # --- playing along with the tree's own shows ----------------------------------------------------------
    @callback
    def begin(self, look: S.Look | None = None) -> None:
        """A tree show starts: stop following (and stop any star show) until end()."""
        if self._show and not self._show.done():
            self._show.cancel()
        self._held += 1
        self.show_look(look)

    @callback
    def show_look(self, look: S.Look | None) -> None:
        if look is not None and self.showing:
            self.hass.async_create_task(self.apply(look))

    @callback
    def end(self) -> None:
        self._held = max(0, self._held - 1)
        if not self.showing:
            self.hass.async_create_task(self._send_target())

    async def during(self, look: S.Look | None, coro) -> None:
        """Show `look` while the tree's show `coro` runs, then follow the tree again."""
        self.begin(look)
        try:
            await coro
        finally:
            self.end()

    @callback
    def countdown_phase(self, phase: str, effect: str | None = None, christmas_eve: bool = False) -> None:
        if phase == "climb":
            self.begin(S.look_for_phase(phase))
        elif phase == "done":
            self.end()
        else:
            self.show_look(S.look_for_phase(phase, effect, christmas_eve))

    @callback
    def until_tree_changes(self, look: S.Look) -> None:
        """Show `look` now; the star follows the tree again at the tree's next change."""
        if self._pending:
            self._pending()
            self._pending = None
        if self._show and not self._show.done():
            self._show.cancel()
        self.hass.async_create_task(self.apply(look))

    def start(self, steps: Iterable[tuple[S.Look | None, float]], name: str = "star show") -> None:
        """Play a show in the background (used by the tree's shows and the star_show action)."""
        self.hass.async_create_background_task(self.play(list(steps)), name)

    async def shutdown(self) -> None:
        if self._pending:
            self._pending()
            self._pending = None
        if self._show and not self._show.done():
            self._show.cancel()

    async def _call(self, domain: str, service: str, data: dict) -> None:
        if not self.present:
            return
        try:
            await self.hass.services.async_call(domain, service, {"entity_id": self.entity_id, **data},
                                                blocking=True)
        except Exception as err:  # noqa: BLE001 - the star is a guest: never break the tree's show
            _LOG.warning("Star %s.%s failed: %s", domain, service, err)
