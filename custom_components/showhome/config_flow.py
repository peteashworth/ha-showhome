"""One config entry covers every ShowHome set and Wi-Fi tree; new ones are added automatically."""
from __future__ import annotations

from typing import Any

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak, async_discovered_service_info)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from . import protocol as P
from . import tree as T
from .const import CONF_SETS, DOMAIN

TITLE = "Holiday ShowHome Lights"


class ShowHomeConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_bluetooth(self, info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        if not P.parse_name(info.name):
            return self.async_abort(reason="not_supported")
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()  # already set up: the running entry picks it up
        self.context["title_placeholders"] = {"name": info.name}
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title=TITLE, data={CONF_SETS: {}})
        self._set_confirm_only()
        return self.async_show_form(step_id="confirm")

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if not any(P.parse_name(i.name) for i in async_discovered_service_info(self.hass)):
            try:
                trees = await T.discover()
            except OSError:
                trees = {}
            if not trees:
                return self.async_abort(reason="no_devices_found")
        return await self.async_step_confirm()
