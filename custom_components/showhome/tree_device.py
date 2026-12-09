"""Wi-Fi trees in Home Assistant: one coordinator per tree, plus finding new trees on the LAN."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import star as S
from . import tree as T
from .star_link import StarLink
from .tree_show import Countdown, Flash

_LOG = logging.getLogger(__name__)
EVENT_HOLDING = "showhome_countdown_holding"  # the day is lit; automations announce here
JINGLE_URL = "/showhome_static/jingle.wav"  # written by sounds.write_jingle at setup
POLL = timedelta(seconds=30)  # the tree reports its real state, so keep HA in step with the app


class TreeDevice(DataUpdateCoordinator[T.TreeState]):
    def __init__(self, hass: HomeAssistant, mac: str, host: str, name: str) -> None:
        super().__init__(hass, _LOG, name=f"ShowHome tree {mac}", update_interval=POLL)
        self.mac, self.label = mac, name
        self.client = T.TreeClient(host, mac)
        self.tree_map: Callable[[], dict] = lambda: {}
        self._show: asyncio.Task | None = None
        self.star: StarLink | None = None  # the tree-top star plays along, if there is one

    def async_update_listeners(self) -> None:
        super().async_update_listeners()
        if self.star and self.data is not None:
            try:
                self.star.tree_changed(self.state)
            except Exception:  # noqa: BLE001 - the star must never fail a tree command
                _LOG.exception("Star couldn't follow the tree")

    @property
    def host(self) -> str:
        return self.client.host

    @host.setter
    def host(self, value: str) -> None:
        if value != self.client.host:
            _LOG.info("Tree %s moved to %s", self.mac, value)
            self.client.host = value
            self.client.token = b"\0\0\0\0"

    async def _async_update_data(self) -> T.TreeState:
        try:
            return await self.client.refresh()
        except T.TreeError as err:
            raise UpdateFailed(str(err)) from err

    @property
    def state(self) -> T.TreeState:
        return self.client.state

    def _stop_show(self) -> None:
        if self._show and not self._show.done() and self._show is not asyncio.current_task():
            self._show.cancel()

    def start_countdown(self, days_left: int, total: int, hold_minutes: float,
                        media_player: str | None = None) -> None:
        """Play the countdown show in the background; any other command to the tree stops it.

        With a media player, the jingle plays on it while the bulbs fill and stops when they're done.
        """
        self._stop_show()
        show = Countdown(self.client, self.tree_map(), days_left, total, hold_minutes * 60,
                         on_done=lambda: self.async_set_updated_data(self.client.state),
                         on_climb=self._jingle(media_player),
                         on_hold=lambda: self.hass.bus.async_fire(
                             EVENT_HOLDING, {"mac": self.mac, "name": self.label, "days_left": days_left}),
                         on_phase=self._star_phase(days_left == 0))
        self._show = self.hass.async_create_background_task(show.run(), f"{self.label} countdown")

    def _star_phase(self, christmas_eve: bool) -> Callable[..., None] | None:
        if not self.star:
            return None
        star = self.star
        return lambda phase, effect=None: star.countdown_phase(phase, effect, christmas_eve)

    def _jingle(self, media_player: str | None) -> Callable[[bool], None] | None:
        if not media_player:
            return None
        try:
            base = get_url(self.hass, prefer_external=False)
        except NoURLAvailableError:
            base = ""

        def on_climb(climbing: bool) -> None:
            if climbing:
                call = ("play_media", {"entity_id": media_player, "media_content_type": "music",
                                       "media_content_id": f"{base}{JINGLE_URL}"})
            else:
                call = ("media_stop", {"entity_id": media_player})
            self.hass.async_create_task(self._media(*call))

        return on_climb

    async def _media(self, service: str, data: dict) -> None:
        try:
            await self.hass.services.async_call("media_player", service, data, blocking=True)
        except Exception as err:  # noqa: BLE001 - the lights carry on without the music
            _LOG.warning("Countdown jingle %s failed: %s", service, err)

    def start_show(self, show: str, colors: list | None = None, seconds: float | None = None) -> None:
        """A short show (shimmer/glow/sparkle/champion/goodbye) in the background; then the tree goes back."""
        self._stop_show()
        flash = Flash(self.client, self.tree_map(), show, colors, seconds)
        run = flash.run()
        if self.star:
            run = self.star.during(S.look_for_flash(show, colors), run)
        self._show = self.hass.async_create_background_task(self._then_update(run), f"{self.label} {show}")

    async def _then_update(self, coro) -> None:
        try:
            await coro
        finally:
            self.async_set_updated_data(self.client.state)

    async def run(self, coro) -> None:
        """Run a command, then show the result straight away."""
        self._stop_show()
        try:
            await coro
        except T.TreeError as err:
            raise HomeAssistantError(f"{self.label}: {err}") from err
        self.async_set_updated_data(self.client.state)

    async def power(self, on: bool) -> None:
        await self.run(self.client.power(on))

    async def set_mode(self, mode: int | None = None, **kw) -> None:
        await self.run(self.client.set_mode(self.state.effect if mode is None else mode, **kw))

    async def shutdown(self) -> None:
        self._stop_show()
        await self.client.close()
