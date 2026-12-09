"""The star joining in: following the tree in HA, the tree's shows, the countdown, star_show and the switch."""
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.showhome import star as S
from custom_components.showhome import tree as T
from custom_components.showhome import tree_show as TS
from custom_components.showhome.star_link import STAR_ENTITY

from .test_tree_entities import setup, tree  # noqa: F401
from .test_tree_show import FakeClient, fast  # noqa: F401


@pytest.fixture
def star(hass: HomeAssistant):
    hass.states.async_set(STAR_ENTITY, "on")
    with patch("custom_components.showhome.star_link.FOLLOW_DELAY", 0):
        yield {"zones": async_mock_service(hass, "lednetwf_ble", "set_zones")}


def mock_light(hass, star):
    """After setup: setting up showhome loads the real light component, which would replace earlier mocks."""
    star["on"] = async_mock_service(hass, "light", "turn_on")
    star["off"] = async_mock_service(hass, "light", "turn_off")


def last_zone_colors(star):
    return tuple(tuple(c) for c in star["zones"][-1].data["colors"])


async def test_countdown_reports_its_phases(fast):  # noqa: F811
    c = FakeClient()
    phases = []
    await TS.Countdown(c, {}, days_left=22, hold=1, on_phase=lambda p, fx=None: phases.append((p, fx))).run()
    names = [p for p, _ in phases]
    assert names == ["climb", "hold", "clear", "finale", "done"]
    assert dict(phases)["finale"] in TS.FINALE_EFFECTS.values()


async def test_star_follows_the_tree(hass: HomeAssistant, tree, star):  # noqa: F811
    dev = next(iter((await setup(hass)).runtime_data.trees.values()))
    await hass.async_block_till_done()
    mock_light(hass, star)
    await dev.set_mode(T.EFFECT_BY_NAME["Waves"].mode)
    await hass.async_block_till_done()
    assert star["zones"][-1].data["effect"] == "loop_right"
    await dev.set_mode(T.EFFECT_BY_NAME["Fireworks"].mode)
    await hass.async_block_till_done()
    assert star["on"][-1].data["effect"] == "Fantasy Fireworks"
    await dev.power(False)
    await hass.async_block_till_done()
    assert star["off"][-1].data == {"entity_id": STAR_ENTITY}


async def test_tree_show_brings_the_star(hass: HomeAssistant, tree, star, fast):  # noqa: F811
    await setup(hass)
    with patch.object(T.TreeClient, "set_pixels", new=AsyncMock()), \
         patch("custom_components.showhome.star_link.asyncio.sleep", new=AsyncMock()):
        await hass.services.async_call("showhome", "tree_show", {
            "entity_id": "light.holiday_tree", "show": "goodbye"}, blocking=True)
        await hass.async_block_till_done(wait_background_tasks=True)
    sent = [tuple(tuple(c) for c in call.data["colors"]) for call in star["zones"]]
    assert S.look_for_flash("goodbye", None).colors in sent


async def test_countdown_brings_the_star(hass: HomeAssistant, tree, star, fast):  # noqa: F811
    await setup(hass)
    with patch.object(T.TreeClient, "set_pixels", new=AsyncMock()):
        await hass.services.async_call("showhome", "countdown", {
            "entity_id": "light.holiday_tree", "days_left": 9, "hold_minutes": 0}, blocking=True)
        await hass.async_block_till_done(wait_background_tasks=True)
    sent = [tuple(tuple(c) for c in call.data["colors"]) for call in star["zones"]]
    assert S.look_for_phase("climb").colors in sent
    assert S.STAR_SHOWS["gold"].colors in sent
    assert S.STAR_SHOWS["comet"].colors in sent


async def test_star_show_action(hass: HomeAssistant, tree, star):  # noqa: F811
    await setup(hass)
    await hass.services.async_call("showhome", "star_show", {"show": "candy", "seconds": 1}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert S.STAR_SHOWS["candy"].colors in [tuple(tuple(c) for c in call.data["colors"]) for call in star["zones"]]


async def test_follow_switch(hass: HomeAssistant, tree, star):  # noqa: F811
    dev = next(iter((await setup(hass)).runtime_data.trees.values()))
    assert hass.states.get("switch.star_follows_tree").state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.star_follows_tree"}, blocking=True)
    n = len(star["zones"])
    await dev.set_mode(T.EFFECT_BY_NAME["Snake"].mode)
    await hass.async_block_till_done()
    assert len(star["zones"]) == n  # not following
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.star_follows_tree"}, blocking=True)
    await hass.async_block_till_done()
    assert star["zones"][-1].data["effect"] == "loop_right"  # caught up: Snake


async def test_star_show_zero_seconds_stays_until_the_tree_changes(hass: HomeAssistant, tree, star):  # noqa: F811
    dev = next(iter((await setup(hass)).runtime_data.trees.values()))
    await hass.async_block_till_done()
    await hass.services.async_call("showhome", "star_show", {"show": "ice", "seconds": 0}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert last_zone_colors(star) == S.STAR_SHOWS["ice"].colors  # not straight back to the tree's look
    await dev.set_mode(T.EFFECT_BY_NAME["Snake"].mode)
    await hass.async_block_till_done()
    assert star["zones"][-1].data["effect"] == "loop_right" and last_zone_colors(star) != S.STAR_SHOWS["ice"].colors


async def test_countdown_cancelled_while_restoring_still_releases_the_star(fast):  # noqa: F811
    """Review finding: a tree command during the restore must not leave the star stuck in show mode."""
    import asyncio
    c = FakeClient()
    phases, gate = [], asyncio.Event()

    async def slow_mode(mode, **kw):
        c.calls.append(("mode", mode))
        if mode == 6:  # the restore
            await gate.wait()
    c.set_mode = slow_mode
    show = TS.Countdown(c, {}, days_left=22, hold=0, on_phase=lambda p, fx=None: phases.append(p))
    with patch.object(TS, "FINALE_SECONDS", 0):
        task = asyncio.ensure_future(show.run())
        while ("mode", 6) not in c.calls:
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert phases[-1] == "done"


async def test_star_back_to_following_after_the_countdown(hass: HomeAssistant, tree, star, fast):  # noqa: F811
    entry = await setup(hass)
    with patch.object(T.TreeClient, "set_pixels", new=AsyncMock()):
        await hass.services.async_call("showhome", "countdown", {
            "entity_id": "light.holiday_tree", "days_left": 9, "hold_minutes": 0}, blocking=True)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert not entry.runtime_data.star.showing
    st = next(iter(entry.runtime_data.trees.values())).state  # wherever the restore left the tree...
    fx = T.EFFECT_BY_MODE[st.mode].name
    assert last_zone_colors(star) == S.look_for_tree(fx, st.colors.get(st.mode, [])).colors  # ...the star matches
