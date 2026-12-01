"""The Holiday Tree panel's websocket API (map storage and live LED control)."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.showhome import tree as T
from custom_components.showhome import tree_api

from .test_tree_entities import MAC, setup, tree  # noqa: F401  (fixture)


@pytest.fixture
async def panel(hass: HomeAssistant, tree):  # noqa: F811
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    with patch.object(tree_api.panel_custom, "async_register_panel", new=AsyncMock()) as reg, \
         patch.object(tree_api, "write_chime"), patch.object(tree_api, "write_jingle"):  # not into the source tree
        await setup(hass)
        await tree_api.async_setup_panel(hass)
        yield reg


async def test_panel_registered_and_lists_trees(hass, panel, hass_ws_client):
    assert panel.call_args.kwargs["frontend_url_path"] == "holiday-tree"
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "showhome/trees"})
    r = await ws.receive_json()
    assert r["result"] == [{"mac": MAC, "name": "Holiday Tree", "lights": 301, "available": True}]


async def test_map_saved_per_side(hass, panel, hass_ws_client):
    ws = await hass_ws_client(hass)
    pts = [[0.5, 0.1], None, [0.25, 0.9]]
    await ws.send_json({"id": 1, "type": "showhome/tree/map/save", "mac": MAC, "side": "front",
                        "points": pts, "photo": "data:image/jpeg;base64,xx"})
    assert (await ws.receive_json())["success"]
    await ws.send_json({"id": 2, "type": "showhome/tree/map", "mac": MAC})
    m = (await ws.receive_json())["result"]
    assert m["front"]["points"] == pts and m["lights"] == 301 and "back" not in m


async def test_live_pixels_and_sections(hass, panel, hass_ws_client):
    with patch.object(T.TreeClient, "set_pixels", new=AsyncMock()) as px, \
         patch.object(T.TreeClient, "set_sections", new=AsyncMock()) as sec:
        ws = await hass_ws_client(hass)
        await ws.send_json({"id": 1, "type": "showhome/tree/pixels", "mac": MAC, "colors": [[255, 0, 0], [0, 0, 0]]})
        assert (await ws.receive_json())["success"]
        px.assert_awaited_once_with([(255, 0, 0), (0, 0, 0)])
        await ws.send_json({"id": 2, "type": "showhome/tree/sections", "mac": MAC,
                            "sections": [[0, 299, [0, 0, 0]], [5, 5, [255, 255, 255]]]})
        assert (await ws.receive_json())["success"]
        sec.assert_awaited_once_with([(0, 299, (0, 0, 0)), (5, 5, (255, 255, 255))])
        await ws.send_json({"id": 3, "type": "showhome/tree/pixels", "mac": "nope", "colors": []})
        assert (await ws.receive_json())["error"]["code"] == "not_found"


def test_section_packets_split_at_35():
    sent = []
    c = T.TreeClient("192.0.2.1", MAC)

    async def cmd(code, data=b""):
        sent.append((code, len(data)))
        return b""
    c._command = cmd
    import asyncio
    asyncio.run(c.set_sections([(i, i, (1, 2, 3)) for i in range(40)]))
    assert sent == [(T.CMD_SECTIONS, 35 * 7), (T.CMD_SECTIONS, 5 * 7)]
    sent.clear()
    asyncio.run(c.set_pixels([(9, 9, 9)] * 300))
    assert sent == [(T.CMD_PIXELS_A, 600), (T.CMD_PIXELS_B, 300)]


async def test_resume_goes_back_to_the_last_effect_not_the_drawing(hass, panel, hass_ws_client):
    dev = tree_api._trees(hass)[MAC]
    dev.client.state.mode, dev.client.state.effect = 0x19, 6
    with patch.object(T.TreeClient, "set_mode", new=AsyncMock()) as sm:
        ws = await hass_ws_client(hass)
        await ws.send_json({"id": 1, "type": "showhome/tree/resume", "mac": MAC})
        assert (await ws.receive_json())["success"]
    assert sm.await_args.args[0] == 6


async def test_panel_script_url_changes_with_the_script(hass, panel):
    """Phones cache the panel script by URL; a new script needs a new URL or they keep the old one."""
    url = panel.call_args.kwargs["module_url"]
    assert url.startswith("/showhome_static/holiday-tree-panel.js?v=")
    assert url.split("?v=")[1] == tree_api.panel_version()


async def test_map_points_may_carry_strength(hass, panel, hass_ws_client):
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "showhome/tree/map/save", "mac": MAC, "side": "back",
                        "points": [[0.5, 0.1, 120.0], None, [0.2, 0.3]]})
    assert (await ws.receive_json())["success"]
