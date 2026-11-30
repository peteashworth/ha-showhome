"""Integration tests with the Bluetooth layer and the radio send mocked."""
import time
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.showhome import protocol as P
from custom_components.showhome.const import CONF_SETS, DOMAIN


class Info:
    def __init__(self, name, address, rssi=-40, age=None):
        self.name, self.address, self.rssi, self.age = name, address, rssi, age

    @property
    def time(self):  # monotonic time of the advert; fresh unless an age is given
        return time.monotonic() - (self.age or 0)


SETS = [Info("LA6000033EE3B", "AA:00:00:00:00:01"), Info("LA6000032885B", "AA:00:00:00:00:02", -60)]


@pytest.fixture
def bt():
    with patch("homeassistant.components.bluetooth.async_register_callback", return_value=lambda: None), \
         patch("custom_components.showhome.mesh.bluetooth.async_discovered_service_info", return_value=SETS), \
         patch("custom_components.showhome.mesh.ShowHomeMesh.send", new_callable=AsyncMock) as send:
        yield send


async def setup(hass, data=None):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, data=data or {CONF_SETS: {}})
    entry.add_to_hass(hass)
    with patch("homeassistant.loader.Integration.dependencies", []):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_sets_found_and_remembered(hass: HomeAssistant, bt):
    entry = await setup(hass)
    assert hass.states.get("light.candy_canes_ee3b").state == "on"
    assert hass.states.get("light.candy_canes_885b") is not None
    assert hass.states.get("light.all_holiday_lights") is not None
    assert hass.states.get("select.candy_canes_ee3b_color").state == "Christmas"
    assert set(entry.data[CONF_SETS]) == {"EE3B", "885B"}


async def test_turn_off_one_set_targets_its_mesh_id(hass: HomeAssistant, bt):
    await setup(hass)
    await hass.services.async_call("light", "turn_off", {"entity_id": "light.candy_canes_ee3b"}, blocking=True)
    dest, *_, data = bt.call_args.args
    assert dest == 0xEE3B and data[5] == 0
    assert hass.states.get("light.candy_canes_ee3b").state == "off"
    assert hass.states.get("light.candy_canes_885b").state == "on"


async def test_all_lights_broadcasts_and_updates_every_set(hass: HomeAssistant, bt):
    await setup(hass)
    await hass.services.async_call("light", "turn_on", {
        "entity_id": "light.all_holiday_lights", "effect": "Fireworks", "brightness": 255}, blocking=True)
    dest, *_, data = bt.call_args.args
    assert dest == 0 and data[5] == 8 and data[7] == 0  # Fireworks = mode 8, level 5
    for e in ("light.candy_canes_ee3b", "light.candy_canes_885b"):
        assert hass.states.get(e).attributes["effect"] == "Fireworks"


async def test_color_select(hass: HomeAssistant, bt):
    await setup(hass)
    await hass.services.async_call("select", "select_option", {
        "entity_id": "select.candy_canes_885b_color", "option": "Halloween"}, blocking=True)
    dest, *_, data = bt.call_args.args
    assert dest == 0x885B and data[6] == 25


async def test_show_is_a_mode_and_color_becomes_its_theme(hass: HomeAssistant, bt):
    await setup(hass)
    await hass.services.async_call("light", "turn_on", {
        "entity_id": "light.all_holiday_lights", "effect": "Show 2"}, blocking=True)
    data = bt.call_args.args[-1]
    assert data[4] & 0x0F == 10 and data[5] == 2 and data[6] == 0  # show 2, Christmas
    color = hass.states.get("select.all_holiday_lights_color")
    assert color.attributes["options"] == P.SHOWS and color.state == "Christmas"
    assert hass.states.get("light.candy_canes_885b").attributes["effect"] == "Show 2"

    await hass.services.async_call("select", "select_option", {
        "entity_id": "select.all_holiday_lights_color", "option": "Halloween"}, blocking=True)
    data = bt.call_args.args[-1]
    assert data[4] & 0x0F == 10 and data[5] == 2 and data[6] == 5  # same show, Halloween

    # a normal mode ends the show and the color list goes back to colors
    await hass.services.async_call("light", "turn_on", {
        "entity_id": "light.all_holiday_lights", "effect": "Blink"}, blocking=True)
    color = hass.states.get("select.all_holiday_lights_color")
    assert color.attributes["options"] == P.COLORS and color.state == "Christmas"
    assert color.attributes["show_themes"] == ["Christmas", "Halloween", "Christmas"]


async def test_unplugged_set_is_unavailable(hass: HomeAssistant, bt):
    with patch("custom_components.showhome.mesh.bluetooth.async_discovered_service_info", return_value=[]):
        await setup(hass, {CONF_SETS: {"EE3B": {"type": "6", "name": "Candy Canes EE3B"}}})
    assert hass.states.get("light.candy_canes_ee3b").state == "unavailable"
    assert hass.states.get("light.all_holiday_lights").state == "unavailable"


async def test_pick_ignores_a_previous_power_ups_address(hass: HomeAssistant, bt):
    entry = await setup(hass)
    mesh = entry.runtime_data.mesh
    cached = [Info("LA6000033EE3B", "OLD:ADDR", rssi=-30, age=20),  # stronger but older
              Info("LA6000033EE3B", "NEW:ADDR", rssi=-70),
              Info("LA6000032885B", "GONE:ADDR", rssi=-20, age=900)]  # long stale
    with patch("custom_components.showhome.mesh.bluetooth.async_discovered_service_info", return_value=cached):
        assert mesh._pick(0xEE3B).address == "NEW:ADDR"
        assert mesh._pick(None).address == "NEW:ADDR"
        assert mesh._pick(0x885B).address == "NEW:ADDR"  # target unheard: best fresh set
