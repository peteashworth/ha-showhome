"""Wi-Fi trees in Home Assistant: one coordinator per tree, plus finding new trees on the LAN."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import tree as T
from .tree_show import Countdown, Flash

_LOG = logging.getLogger(__name__)
POLL = timedelta(seconds=30)  # the tree reports its real state, so keep HA in step with the app


class TreeDevice(DataUpdateCoordinator[T.TreeState]):
    def __init__(self, hass: HomeAssistant, mac: str, host: str, name: str) -> None:
        super().__init__(hass, _LOG, name=f"ShowHome tree {mac}", update_interval=POLL)
        self.mac, self.label = mac, name
        self.client = T.TreeClient(host, mac)
        self.tree_map: Callable[[], dict] = lambda: {}
        self._show: asyncio.Task | None = None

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

    def start_countdown(self, days_left: int, total: int, hold_minutes: float) -> None:
        """Play the countdown show in the background; any other command to the tree stops it."""
        self._stop_show()
        show = Countdown(self.client, self.tree_map(), days_left, total, hold_minutes * 60,
                         on_done=lambda: self.async_set_updated_data(self.client.state))
        self._show = self.hass.async_create_background_task(show.run(), f"{self.label} countdown")

    def start_show(self, show: str, colors: list | None = None, seconds: float | None = None) -> None:
        """A short show (shimmer/glow/sparkle/champion/goodbye) in the background; then the tree goes back."""
        self._stop_show()
        flash = Flash(self.client, self.tree_map(), show, colors, seconds)
        self._show = self.hass.async_create_background_task(self._then_update(flash.run()), f"{self.label} {show}")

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
