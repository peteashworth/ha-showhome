"""The countdown show and its drawing helpers, against a fake tree."""
import asyncio
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.showhome import tree as T
from custom_components.showhome import tree_show as S

from .test_tree_entities import setup, tree  # noqa: F401


def grid_map(cols=20, rows=15):
    """A fake front map: bulbs on a cols x rows grid filling the photo."""
    pts = [[(i % cols + 0.5) / cols, (i // cols + 0.5) / rows] for i in range(cols * rows)]
    return {"front": {"points": pts + [None] * (T.LIGHTS - len(pts))}}


def test_bands_are_equal_runs_of_the_string():
    """One day = one run of the string, plug end first (Pete, 2026-11-30): the camera map is too noisy."""
    b = S.bands(301, 24)
    assert b[0] == 0 and b[300] == 23 and sorted(b) == b
    assert all(12 <= b.count(d) <= 13 for d in range(24))


class FakeClient:
    def __init__(self):
        self.frames, self.calls = [], []
        self.state = T.TreeState(on=True, mode=6, effect=6)

    async def set_pixels(self, colors):
        self.frames.append(list(colors))

    async def set_mode(self, mode, **kw):
        self.calls.append(("mode", mode))

    async def power(self, on):
        self.calls.append(("power", on))


_real_sleep = asyncio.sleep


async def _no_wait(*_):
    await _real_sleep(0)


@pytest.fixture
def fast():
    with patch("custom_components.showhome.tree_show.asyncio.sleep", new=_no_wait):
        yield


async def test_countdown_fills_flashes_holds_clears_and_restores(fast):
    c = FakeClient()
    done = []
    show = S.Countdown(c, grid_map(40, 30), days_left=23, hold=300, on_done=lambda: done.append(1))
    await show.run()
    assert c.frames[0] == [S.OFF] * T.LIGHTS
    hold = show._countdown_frame(1)  # December 1: 1 of 24 bands
    assert hold in c.frames
    assert 0 < sum(1 for col in hold if col in (S.RED, S.GREEN)) < T.LIGHTS / 10
    dimmed = {S.scale(S.RED, 0.12), S.scale(S.GREEN, 0.12)}  # the bands dimmed behind a number
    assert not any(dimmed & set(f) for f in c.frames)  # no number: too few bulbs to read one (Pete, 2026-11-30)
    assert c.frames[-1].count(S.OFF) == T.LIGHTS  # cleared
    assert c.calls == [("mode", 6)] and done == [1]


async def test_christmas_eve_lights_everything(fast):
    c = FakeClient()
    await S.Countdown(c, {}, days_left=0, hold=0).run()
    hold = [f for f in c.frames if all(col in (S.RED, S.GREEN) for col in f)]
    assert hold  # every band lit


async def test_interrupted_show_leaves_the_tree_alone():
    c = FakeClient()
    task = asyncio.ensure_future(S.Countdown(c, {}, days_left=5, hold=60).run())
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert c.calls == []


async def test_countdown_action_starts_the_show(hass: HomeAssistant, tree):  # noqa: F811
    await setup(hass)
    with patch("custom_components.showhome.tree_device.TreeDevice.start_countdown") as start:
        await hass.services.async_call("showhome", "countdown", {
            "entity_id": "light.holiday_tree", "days_left": 7, "hold_minutes": 2}, blocking=True)
    start.assert_called_once_with(7, 24, 2.0)


async def test_flash_restores(fast):
    c = FakeClient()
    await S.Flash(c, {}, "shimmer").run()
    assert c.frames and c.calls == [("mode", 6)]


async def test_glow_uses_color(fast):
    c = FakeClient()
    await S.Flash(c, {}, "glow", colors=[(255, 0, 0)], seconds=4).run()
    assert [(255, 0, 0)] * T.LIGHTS in c.frames


async def test_goodbye_ends_at_top(fast):
    c = FakeClient()
    await S.Flash(c, {}, "goodbye").run()
    last_lit = [f for f in c.frames if any(col != S.OFF for col in f)][-1]
    band = S.bands(T.LIGHTS, 24)
    assert all(band[i] >= 21 for i, col in enumerate(last_lit) if col != S.OFF)


async def test_champion_shows_both_colors_when_tied(fast):
    c = FakeClient()
    await S.Flash(c, {}, "champion", colors=[(150, 0, 255), (255, 200, 0)]).run()
    held = max(c.frames, key=lambda f: sum(col != S.OFF for col in f))
    assert (150, 0, 255) in held and (255, 200, 0) in held


async def test_tree_show_action(hass: HomeAssistant, tree):  # noqa: F811
    await setup(hass)
    with patch("custom_components.showhome.tree_device.TreeDevice.start_show") as start:
        await hass.services.async_call("showhome", "tree_show", {
            "entity_id": "light.holiday_tree", "show": "glow", "colors": [[255, 0, 0]], "seconds": 3}, blocking=True)
    start.assert_called_once_with("glow", [(255, 0, 0)], 3.0)


async def test_flash_after_drawing_restores_the_last_effect(fast):
    c = FakeClient()
    c.state.mode = 0x19  # pixels, e.g. right after the Map or Draw tab
    await S.Flash(c, {}, "glow").run()
    assert c.calls == [("mode", 6)]


def test_bulb_goes_to_the_side_that_saw_it_brighter():
    """A back bulb shining through the branches is seen from the front too, but dimmer."""
    tree_map = {"front": {"points": [[0.5, 0.5, 40], [0.2, 0.2, 200], [0.3, 0.3]]},
                "back": {"points": [[0.4, 0.5, 180], [0.8, 0.2, 60], [0.6, 0.3]]}}
    out = S.combine(tree_map, 3)
    assert out[0]["back"] is True       # the back saw it 180 vs 40 from the front
    assert out[1]["back"] is False and out[1]["x"] == 0.2
    assert out[2]["back"] is False      # old maps without strengths: front wins, as before


async def test_climb_lights_one_bulb_at_a_time_alternating_red_green(fast):
    """Pete, 2026-11-30: fill slowly, bulb by bulb, red/green alternating."""
    c = FakeClient()
    show = S.Countdown(c, {}, days_left=22, hold=1)  # Dec 2: two bands
    await show.run()
    lit = sum(1 for b in show.band if b < 2)
    climb = c.frames[1:1 + lit]
    for k, frame in enumerate(climb, 1):
        assert [col != S.OFF for col in frame[:lit]] == [True] * k + [False] * (lit - k)
        assert frame[k - 1] == (S.RED if (k - 1) % 2 == 0 else S.GREEN)
        assert all(col == S.OFF for col in frame[lit:])
    hold = show._countdown_frame(2)
    assert hold[0] == S.RED and hold[1] == S.GREEN and hold[lit] == S.WARM_DIM
