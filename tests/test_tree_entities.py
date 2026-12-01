"""Wi-Fi tree entities, with a simulated tree in place of the network."""
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.showhome import tree as T
from custom_components.showhome.const import CONF_SETS, CONF_TREES, DOMAIN

MAC = "cc:50:e3:70:a5:5d"


class FakeTree:
    """Stands in for TreeClient.refresh/power/set_mode, keeping a TreeState like the real one."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.fail = False
        self.state = T.TreeState(on=True, mode=6, speed={6: 3}, bright={6: 4}, option={6: 10},
                                 colors={6: [(0xFE, 0, 0), (0, 0xFE, 0)]})

    def install(self):
        fake = self

        async def refresh(client):
            if fake.fail:
                raise T.TreeError("no answer")
            client.state = fake.state
            return fake.state

        async def power(client, on):
            fake.calls.append(("power", on))
            if fake.fail:
                raise T.TreeError("no answer")
            client.state.on = on

        async def set_mode(client, mode, **kw):
            fake.calls.append(("mode", mode, kw))
            if fake.fail:
                raise T.TreeError("no answer")
            st = client.state
            st.on, st.mode = True, mode
            if mode in T.EFFECT_BY_MODE:
                st.effect = mode
            if "colors" in kw:
                st.colors[mode] = list(kw["colors"])
            if "speed" in kw:
                st.speed[mode] = kw["speed"]
            if "bright" in kw:
                st.bright[mode] = kw["bright"]

        return patch.multiple(T.TreeClient, refresh=refresh, power=power, set_mode=set_mode)


@pytest.fixture
def tree():
    fake = FakeTree()
    with patch("homeassistant.components.bluetooth.async_register_callback", return_value=lambda: None), \
         patch("custom_components.showhome.mesh.bluetooth.async_discovered_service_info", return_value=[]), \
         fake.install():
        yield fake


async def setup(hass, trees=None):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, data={
        CONF_SETS: {}, CONF_TREES: trees if trees is not None else {MAC: {"host": "192.0.2.7", "name": "Holiday Tree"}}})
    entry.add_to_hass(hass)
    with patch("homeassistant.loader.Integration.dependencies", []):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_tree_reports_its_real_state(hass: HomeAssistant, tree):
    await setup(hass)
    light = hass.states.get("light.holiday_tree")
    assert light.state == "on" and light.attributes["effect"] == "Twinkle"
    assert light.attributes["rgb_color"] == (255, 0, 0)
    assert hass.states.get("select.holiday_tree_palette").state == "Christmas"
    assert hass.states.get("number.holiday_tree_speed").state == "4"
    detail = hass.states.get("number.holiday_tree_effect_detail")
    assert detail.state == "10" and detail.attributes["controls"] == "Twinkles"


async def test_effect_colour_and_palette(hass: HomeAssistant, tree):
    await setup(hass)
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.holiday_tree", "effect": "Snake"}, blocking=True)
    assert tree.calls[-1] == ("mode", 5, {})
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.holiday_tree", "rgb_color": (0, 0, 255)}, blocking=True)
    assert tree.calls[-1] == ("mode", 5, {"colors": [(0, 0, 0xFE)]})
    await hass.services.async_call("select", "select_option", {
        "entity_id": "select.holiday_tree_palette", "option": "Candy Cane"}, blocking=True)
    assert tree.calls[-1][2]["colors"] == T.PALETTES["Candy Cane"]
    assert hass.states.get("select.holiday_tree_palette").state == "Candy Cane"
    await hass.services.async_call("number", "set_value", {"entity_id": "number.holiday_tree_speed", "value": 5}, blocking=True)
    assert tree.calls[-1] == ("mode", 5, {"speed": 4})


async def test_off_and_errors(hass: HomeAssistant, tree):
    await setup(hass)
    await hass.services.async_call("light", "turn_off", {"entity_id": "light.holiday_tree"}, blocking=True)
    assert tree.calls[-1] == ("power", False)
    assert hass.states.get("light.holiday_tree").state == "off"
    tree.fail = True
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("light", "turn_on", {"entity_id": "light.holiday_tree"}, blocking=True)


async def test_new_tree_is_discovered_and_saved(hass: HomeAssistant, tree, no_lan_discovery):
    no_lan_discovery.return_value = {MAC: "192.0.2.9"}
    entry = await setup(hass, trees={})
    await hass.async_block_till_done()
    assert hass.states.get("light.holiday_tree").state == "on"
    assert entry.data[CONF_TREES][MAC] == {"host": "192.0.2.9", "name": "Holiday Tree"}
