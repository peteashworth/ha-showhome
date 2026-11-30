"""Wi-Fi trees in Home Assistant: one coordinator per tree, plus finding new trees on the LAN."""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import tree as T

_LOG = logging.getLogger(__name__)
POLL = timedelta(seconds=30)  # the tree reports its real state, so keep HA in step with the app


class TreeDevice(DataUpdateCoordinator[T.TreeState]):
    def __init__(self, hass: HomeAssistant, mac: str, host: str, name: str) -> None:
        super().__init__(hass, _LOG, name=f"ShowHome tree {mac}", update_interval=POLL)
        self.mac, self.label = mac, name
        self.client = T.TreeClient(host, mac)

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

    async def run(self, coro) -> None:
        """Run a command, then show the result straight away."""
        try:
            await coro
        except T.TreeError as err:
            raise HomeAssistantError(f"{self.label}: {err}") from err
        self.async_set_updated_data(self.client.state)

    async def power(self, on: bool) -> None:
        await self.run(self.client.power(on))

    async def set_mode(self, mode: int | None = None, **kw) -> None:
        await self.run(self.client.set_mode(self.state.mode if mode is None else mode, **kw))

    async def shutdown(self) -> None:
        await self.client.close()
