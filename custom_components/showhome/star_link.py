"""The tree-top star in Home Assistant: send star looks through lednetwf_ble and follow the tree.

The star is another integration's light (lednetwf_ble, BLE), so looks go out as HA actions:
`lednetwf_ble.set_zones` for 30-colour animations and `light.turn_on` for built-in scenes and single
colours. Zone updates make the star flicker briefly, so a look the star already shows is never resent.

All sends go through one worker, newest wins: if looks pile up behind a slow BLE write, only the latest
is sent next. The star is a guest of the tree's shows: nothing here may raise into tree code.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event

from . import star as S
from . import tree as T

_LOG = logging.getLogger(__name__)
STAR_ENTITY = "light.tree_star"
FOLLOW_DELAY = 2.0  # seconds: let a burst of tree changes settle before the star (which flickers) follows
OFF = "off"
_GONE = (None, STATE_UNAVAILABLE, STATE_UNKNOWN)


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
        self._held = 0  # tree shows in progress: the star plays along instead of following
        self._show: asyncio.Task | None = None  # a star show of its own (play)
        self._pending: CALLBACK_TYPE | None = None  # the follow delay
        self._want: tuple | None = None  # next send for the worker: (look or OFF, brightness)
        self._sent: tuple | None = None  # what the star shows now, as far as we know
        self._worker: asyncio.Task | None = None
        self._idle = asyncio.Event()
        self._idle.set()
        self._closed = False
        self._unsub: CALLBACK_TYPE | None = None

    @property
    def present(self) -> bool:
        st = self.hass.states.get(self.entity_id)
        return st is not None and st.state not in _GONE

    @property
    def showing(self) -> bool:
        return self._held > 0 or (self._show is not None and not self._show.done())

    @callback
    def attach(self) -> None:
        """Watch the star: when it appears (after an HA restart) or comes back from a power cut, catch it up."""
        @callback
        def changed(event: Event) -> None:
            old, new = event.data.get("old_state"), event.data.get("new_state")
            was = old.state if old else None
            now = new.state if new else None
            if was in _GONE and now not in _GONE:
                self._sent = None  # whatever it showed before is gone
                if self.following and not self.showing:
                    self._schedule()

        self._unsub = async_track_state_change_event(self.hass, [self.entity_id], changed)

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

    @callback
    def set_following(self, on: bool) -> None:
        self.following = on
        if on and not self.showing:
            self._schedule()
        elif not on:
            self._cancel_pending()

    @callback
    def _cancel_pending(self) -> None:
        if self._pending:
            self._pending()
            self._pending = None

    @callback
    def _schedule(self) -> None:
        self._cancel_pending()
        if self._closed or not self.present:
            return
        if self.delay <= 0:
            self._follow_now()
            return

        @callback
        def fire(_now) -> None:
            self._pending = None
            self._follow_now()

        self._pending = async_call_later(self.hass, self.delay, fire)

    @callback
    def _follow_now(self) -> None:
        if self._target is None or not self.following or self.showing:
            return
        self._request(self._target, self._brightness)

    # --- the sender -----------------------------------------------------------------------------------------
    @callback
    def _request(self, look: S.Look | str, brightness: int = 255) -> None:
        if self._closed:
            return
        self._want = (look, brightness)
        self._idle.clear()
        if self._worker is None or self._worker.done():
            self._worker = self.hass.async_create_background_task(self._work(), "showhome star")

    async def _work(self) -> None:
        try:
            while self._want is not None and not self._closed:
                item, self._want = self._want, None
                if item == self._sent:
                    continue
                self._sent = item if await self._send(*item) else None
        finally:
            self._idle.set()

    async def _send(self, look: S.Look | str, brightness: int) -> bool:
        if look == OFF:
            return await self._call("light", "turn_off", {})
        if look.builtin:
            return await self._call("light", "turn_on", {"effect": look.builtin, "brightness": brightness})
        if look.rgb:
            return await self._call("light", "turn_on", {"rgb_color": list(look.rgb), "brightness": brightness})
        if look.zone_effect:
            return await self._call("lednetwf_ble", "set_zones", {
                "colors": [list(c) for c in look.colors], "effect": look.zone_effect,
                "speed": look.speed, "brightness": brightness})
        return False

    async def apply(self, look: S.Look, brightness: int = 255) -> None:
        """Send a look and wait until the star has it (or the send failed)."""
        self._request(look, brightness)
        await self._idle.wait()

    # --- the star's own shows -------------------------------------------------------------------------------
    async def play(self, steps: Iterable[tuple[S.Look | None, float]]) -> None:
        """Play looks one after another (a look of None keeps the previous one), then follow the tree again.

        A new show replaces one that is still playing.
        """
        me = asyncio.current_task()
        if self._show is not None and not self._show.done() and self._show is not me:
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
                    self._follow_now()

    def start(self, steps: Iterable[tuple[S.Look | None, float]], name: str = "star show") -> None:
        """Play a show in the background (the star_show action)."""
        if not self._closed:
            self.hass.async_create_background_task(self.play(list(steps)), name)

    @callback
    def until_tree_changes(self, look: S.Look) -> None:
        """Show `look` now; the star follows the tree again at the tree's next change.

        Ignored while a tree show has the star (the next phase would replace it anyway).
        """
        if self._held:
            _LOG.info("Star show skipped: the tree's show has the star")
            return
        self._cancel_pending()
        if self._show and not self._show.done():
            self._show.cancel()
        self._request(look)

    # --- playing along with the tree's own shows ----------------------------------------------------------
    @callback
    def begin(self, look: S.Look | None = None) -> None:
        """A tree show starts: stop following (and stop any star show) until end()."""
        if self._show and not self._show.done():
            self._show.cancel()
        self._cancel_pending()
        self._held += 1
        self.show_look(look)

    @callback
    def show_look(self, look: S.Look | None) -> None:
        """Part of a tree show. With following switched off, the star is left alone."""
        if look is not None and self._held and self.following:
            self._request(look)

    @callback
    def end(self) -> None:
        self._held = max(0, self._held - 1)
        if not self.showing:
            self._follow_now()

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

    # --- plumbing -------------------------------------------------------------------------------------------
    async def shutdown(self) -> None:
        self._closed = True
        self._cancel_pending()
        if self._unsub:
            self._unsub()
            self._unsub = None
        for task in (self._show, self._worker):
            if task and not task.done():
                task.cancel()

    async def _call(self, domain: str, service: str, data: dict) -> bool:
        if self._closed or not self.present:
            return False
        try:
            await self.hass.services.async_call(domain, service, {"entity_id": self.entity_id, **data},
                                                blocking=True)
            return True
        except Exception as err:  # noqa: BLE001 - the star is a guest: never break the tree's show
            _LOG.warning("Star %s.%s failed: %s", domain, service, err)
            return False
