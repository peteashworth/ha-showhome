"""StarLink: sending looks to the star (lednetwf_ble) and following the tree."""
import asyncio

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.showhome import star as S
from custom_components.showhome import tree as T
from custom_components.showhome.star_link import STAR_ENTITY, StarLink


def tree_state(on=True, mode=6, colors=None, bright=4):
    return T.TreeState(on=on, mode=mode, effect=mode if mode in T.EFFECT_BY_MODE else 0,
                       bright={mode: bright}, colors={mode: colors or [(0xFE, 0, 0), (0, 0xFE, 0)]})


@pytest.fixture
def calls(hass: HomeAssistant):
    hass.states.async_set(STAR_ENTITY, "on")
    return {
        "zones": async_mock_service(hass, "lednetwf_ble", "set_zones"),
        "on": async_mock_service(hass, "light", "turn_on"),
        "off": async_mock_service(hass, "light", "turn_off"),
    }


@pytest.fixture
def link(hass: HomeAssistant):
    return StarLink(hass, delay=0)


async def test_zone_look_goes_to_set_zones(hass, calls, link):
    look = S.STAR_SHOWS["candy"]
    await link.apply(look)
    data = calls["zones"][-1].data
    assert data["entity_id"] == STAR_ENTITY
    assert [tuple(c) for c in data["colors"]] == list(look.colors)
    assert data["effect"] == "loop_right" and data["speed"] == look.speed and data["brightness"] == 255


async def test_builtin_and_colour_looks_go_to_light_turn_on(hass, calls, link):
    await link.apply(S.STAR_SHOWS["fireworks"])
    assert calls["on"][-1].data == {"entity_id": STAR_ENTITY, "effect": "Fantasy Fireworks", "brightness": 255}
    await link.apply(S.Look(rgb=(255, 160, 64)))
    assert calls["on"][-1].data == {"entity_id": STAR_ENTITY, "rgb_color": [255, 160, 64], "brightness": 255}


async def test_follows_the_tree_once_per_change(hass, calls, link):
    link.tree_changed(tree_state())
    link.tree_changed(tree_state())  # the 30 s poll: nothing new, no flicker
    await hass.async_block_till_done()
    assert len(calls["zones"]) == 1
    assert calls["zones"][0].data["effect"] == "blink"  # Twinkle
    link.tree_changed(tree_state(mode=10))  # Waves
    await hass.async_block_till_done()
    assert len(calls["zones"]) == 2 and calls["zones"][1].data["effect"] == "loop_right"


async def test_tree_brightness_carries_over(hass, calls, link):
    link.tree_changed(tree_state(bright=1))
    await hass.async_block_till_done()
    assert calls["zones"][-1].data["brightness"] == 102  # level 1 of 0-4


async def test_tree_off_turns_star_off_and_back(hass, calls, link):
    link.tree_changed(tree_state())
    link.tree_changed(tree_state(on=False))
    await hass.async_block_till_done()
    assert calls["off"][-1].data == {"entity_id": STAR_ENTITY}
    link.tree_changed(tree_state())
    await hass.async_block_till_done()
    assert len(calls["zones"]) == 2


async def test_drawing_mode_leaves_star_alone(hass, calls, link):
    link.tree_changed(tree_state(mode=43))  # pixel drawing: not an effect
    await hass.async_block_till_done()
    assert not calls["zones"] and not calls["on"] and not calls["off"]


async def test_no_star_entity_no_calls(hass, link):
    zones = async_mock_service(hass, "lednetwf_ble", "set_zones")
    link.tree_changed(tree_state())
    await link.apply(S.STAR_SHOWS["candy"])
    await hass.async_block_till_done()
    assert not zones


async def test_follow_switch(hass, calls, link):
    link.following = False
    link.tree_changed(tree_state())
    await hass.async_block_till_done()
    assert not calls["zones"]
    link.set_following(True)  # catches up with what the tree is doing now
    await hass.async_block_till_done()
    assert calls["zones"][-1].data["effect"] == "blink"


async def test_show_then_back_to_following(hass, calls, link):
    link.tree_changed(tree_state())
    await hass.async_block_till_done()
    task = hass.async_create_task(link.play([(S.STAR_SHOWS["comet"], 0.05), (S.STAR_SHOWS["burst"], 0.05)]))
    await asyncio.sleep(0.01)
    link.tree_changed(tree_state(mode=10))  # tree changes mid-show: remembered, not sent
    await asyncio.sleep(0.01)
    assert calls["zones"][-1].data["speed"] == S.STAR_SHOWS["comet"].speed
    await task
    await hass.async_block_till_done()
    effects = [c.data["effect"] for c in calls["zones"]]
    assert effects == ["blink", "loop_right", "blink", "loop_right"]  # twinkle, comet, burst, then Waves


async def test_new_show_replaces_running_show(hass, calls, link):
    link.tree_changed(tree_state())
    await hass.async_block_till_done()
    first = hass.async_create_task(link.play([(S.STAR_SHOWS["comet"], 5)]))
    await asyncio.sleep(0.01)
    await link.play([(S.STAR_SHOWS["burst"], 0)])
    await hass.async_block_till_done()
    assert first.done()
    speeds = [c.data["speed"] for c in calls["zones"]]
    # twinkle, comet, burst, then back to twinkle once: the cancelled comet show doesn't send the tree's look
    assert speeds == [45, S.STAR_SHOWS["comet"].speed, S.STAR_SHOWS["burst"].speed, 45]


async def test_same_look_is_not_sent_twice(hass, calls, link):
    """Zone updates flicker the star: a look it already shows is not sent again (e.g. after the countdown)."""
    link.tree_changed(tree_state())
    await hass.async_block_till_done()
    link.begin(None)
    link.tree_changed(tree_state(mode=43))  # drawing mode during a show
    link.end()
    await hass.async_block_till_done()
    link.tree_changed(tree_state())  # back to Twinkle: the star already shows it
    await hass.async_block_till_done()
    assert len(calls["zones"]) == 1


async def test_latest_look_wins_when_sends_overlap(hass, calls, link):
    gate = asyncio.Event()
    order = []

    async def slow(call):
        order.append(call.data["speed"])
        if len(order) == 1:
            await gate.wait()  # the first BLE write is slow
    hass.services.async_register("lednetwf_ble", "set_zones", slow)
    link.begin(S.STAR_SHOWS["comet"])
    await asyncio.sleep(0.01)
    link.show_look(S.STAR_SHOWS["gold"])
    link.show_look(S.STAR_SHOWS["burst"])  # gold is superseded before it is sent
    gate.set()
    await hass.async_block_till_done()
    assert order == [S.STAR_SHOWS["comet"].speed, S.STAR_SHOWS["burst"].speed]


async def test_star_show_during_a_tree_show_does_not_crash(hass, calls, link):
    link.begin(S.STAR_SHOWS["gold"])
    await link.play([(S.STAR_SHOWS["candy"], 0)])
    await hass.async_block_till_done()
    assert calls["zones"][-1].data["speed"] == S.STAR_SHOWS["candy"].speed


async def test_star_coming_back_gets_the_trees_look(hass, link):
    """After an HA restart (lednetwf_ble loads after us) or a power blip, the star catches up."""
    zones = async_mock_service(hass, "lednetwf_ble", "set_zones")
    link.attach()
    link.tree_changed(tree_state())
    await hass.async_block_till_done()
    assert not zones  # no star yet
    hass.states.async_set(STAR_ENTITY, "unavailable")
    await hass.async_block_till_done()
    assert not zones
    hass.states.async_set(STAR_ENTITY, "on")
    await hass.async_block_till_done()
    assert zones and zones[-1].data["effect"] == "blink"
    await link.shutdown()


async def test_not_following_keeps_shows_off_the_star(hass, calls, link):
    link.set_following(False)
    link.begin(S.STAR_SHOWS["gold"])
    link.show_look(S.STAR_SHOWS["comet"])
    link.end()
    await hass.async_block_till_done()
    assert not calls["zones"]


async def test_nothing_is_sent_after_shutdown(hass, calls, link):
    link.begin(None)
    await link.shutdown()
    link.end()  # e.g. the countdown's "done" arriving after unload
    link.tree_changed(tree_state(mode=10))
    await hass.async_block_till_done()
    assert not calls["zones"]


async def test_until_tree_changes_is_ignored_during_a_tree_show(hass, calls, link):
    link.begin(S.STAR_SHOWS["gold"])
    await hass.async_block_till_done()
    link.until_tree_changes(S.STAR_SHOWS["ice"])
    await hass.async_block_till_done()
    assert calls["zones"][-1].data["effect"] == "breath"  # still the show's gold
