"""The Holiday Tree panel: a sidebar page (Draw + Map) and the websocket API it uses.

The map says where each bulb sits on the tree, as seen from the front and from the back, with a
photo of each side. It's made once on a phone (the Map tab lights one bulb at a time while the camera
watches) and kept in HA's storage.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components import panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from . import tree as T
from .const import DOMAIN
from .sounds import write_chime, write_jingle

PANEL_URL = "holiday-tree"
STATIC_URL = "/showhome_static"
SIDES = ("front", "back")
RGB = vol.All([vol.All(int, vol.Range(0, 255))], vol.Length(3, 3))


def _trees(hass: HomeAssistant) -> dict:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if getattr(entry, "runtime_data", None):
            return entry.runtime_data.trees
    return {}


class TreeMaps:
    """Bulb positions per tree: {mac: {lights, front: {points, photo}, back: {...}}}."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict] = Store(hass, 1, f"{DOMAIN}.tree_maps")
        self.data: dict[str, dict] = {}

    async def load(self) -> None:
        self.data = await self._store.async_load() or {}

    def get(self, mac: str) -> dict:
        return self.data.get(mac) or {"lights": T.LIGHTS}

    async def save_side(self, mac: str, side: str, points: list, photo: str | None) -> None:
        m = self.data.setdefault(mac, {"lights": T.LIGHTS})
        m[side] = {"points": points, "photo": photo}
        await self._store.async_save(self.data)

    async def clear(self, mac: str) -> None:
        self.data.pop(mac, None)
        await self._store.async_save(self.data)


def panel_version() -> str:
    """Short hash of the panel script, so its URL changes whenever it does (phones cache by URL)."""
    return hashlib.sha1((Path(__file__).parent / "frontend" / "holiday-tree-panel.js").read_bytes()).hexdigest()[:10]


async def async_setup_panel(hass: HomeAssistant) -> None:
    """Once per HA start: static files, websocket commands and the sidebar entry."""
    if hass.data.get(f"{DOMAIN}_panel"):
        return
    maps = hass.data[f"{DOMAIN}_panel"] = TreeMaps(hass)
    await maps.load()
    await hass.async_add_executor_job(write_chime, Path(__file__).parent / "frontend" / "chime.wav")
    await hass.async_add_executor_job(write_jingle, Path(__file__).parent / "frontend" / "jingle.wav")
    await hass.http.async_register_static_paths([
        StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), cache_headers=False)])
    for cmd in (ws_trees, ws_map_get, ws_map_save, ws_map_clear, ws_sections, ws_pixels, ws_resume):
        websocket_api.async_register_command(hass, cmd)
    await panel_custom.async_register_panel(
        hass, frontend_url_path=PANEL_URL, webcomponent_name="holiday-tree-panel",
        module_url=f"{STATIC_URL}/holiday-tree-panel.js?v={await hass.async_add_executor_job(panel_version)}", sidebar_title="Holiday Tree",
        sidebar_icon="mdi:pine-tree", require_admin=False, embed_iframe=False)


def _tree(hass: HomeAssistant, connection, msg) -> Any:
    dev = _trees(hass).get(msg["mac"])
    if dev is None:
        connection.send_error(msg["id"], "not_found", "No such tree")
    return dev


@websocket_api.websocket_command({vol.Required("type"): "showhome/trees"})
@callback
def ws_trees(hass, connection, msg) -> None:
    connection.send_result(msg["id"], [
        {"mac": mac, "name": dev.label, "lights": T.LIGHTS, "available": dev.last_update_success}
        for mac, dev in _trees(hass).items()])


@websocket_api.websocket_command({vol.Required("type"): "showhome/tree/map", vol.Required("mac"): str})
@callback
def ws_map_get(hass, connection, msg) -> None:
    connection.send_result(msg["id"], hass.data[f"{DOMAIN}_panel"].get(msg["mac"]))


@websocket_api.websocket_command({
    vol.Required("type"): "showhome/tree/map/save", vol.Required("mac"): str,
    vol.Required("side"): vol.In(SIDES),
    vol.Required("points"): [vol.Any(None, vol.All([vol.Coerce(float)], vol.Length(2, 3)))],  # x, y and (newer maps) how bright it looked
    vol.Optional("photo"): vol.Any(None, str)})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_map_save(hass, connection, msg) -> None:
    await hass.data[f"{DOMAIN}_panel"].save_side(msg["mac"], msg["side"], msg["points"], msg.get("photo"))
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "showhome/tree/map/clear", vol.Required("mac"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_map_clear(hass, connection, msg) -> None:
    await hass.data[f"{DOMAIN}_panel"].clear(msg["mac"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command({
    vol.Required("type"): "showhome/tree/sections", vol.Required("mac"): str,
    vol.Required("sections"): [vol.All(vol.ExactSequence([int, int, RGB]))]})
@websocket_api.async_response
async def ws_sections(hass, connection, msg) -> None:
    if (dev := _tree(hass, connection, msg)) is None:
        return
    try:
        await dev.client.set_sections([(a, b, tuple(c)) for a, b, c in msg["sections"]])
    except T.TreeError as err:
        connection.send_error(msg["id"], "unreachable", str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command({
    vol.Required("type"): "showhome/tree/pixels", vol.Required("mac"): str,
    vol.Required("colors"): [RGB]})
@websocket_api.async_response
async def ws_pixels(hass, connection, msg) -> None:
    if (dev := _tree(hass, connection, msg)) is None:
        return
    try:
        await dev.client.set_pixels([tuple(c) for c in msg["colors"]])
    except T.TreeError as err:
        connection.send_error(msg["id"], "unreachable", str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "showhome/tree/resume", vol.Required("mac"): str})
@websocket_api.async_response
async def ws_resume(hass, connection, msg) -> None:
    """Leave drawing: put the tree's effect back."""
    if (dev := _tree(hass, connection, msg)) is None:
        return
    try:
        await dev.set_mode()
    except Exception as err:  # noqa: BLE001 - reported to the page
        connection.send_error(msg["id"], "unreachable", str(err))
        return
    connection.send_result(msg["id"])
