"""The countdown show and its drawing helpers, against a fake tree."""
import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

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
    assert c.calls[-1] == ("mode", 6) and done == [1]  # back to what it was doing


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
    start.assert_called_once_with(7, 24, 2.0, None)


async def test_countdown_plays_the_jingle_only_while_the_bulbs_fill(hass: HomeAssistant, tree, fast):  # noqa: F811
    await setup(hass)
    played = async_mock_service(hass, "media_player", "play_media")
    stopped = async_mock_service(hass, "media_player", "media_stop")
    with patch.object(T.TreeClient, "set_pixels", new=AsyncMock()):
        await hass.services.async_call("showhome", "countdown", {
            "entity_id": "light.holiday_tree", "days_left": 22, "hold_minutes": 0,
            "media_player": "media_player.tablet"}, blocking=True)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert played[0].data["entity_id"] == "media_player.tablet"
    assert played[0].data["media_content_id"].endswith("/showhome_static/jingle.wav")
    assert stopped[0].data["entity_id"] == "media_player.tablet"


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
    assert hold[0] == S.RED and hold[1] == S.GREEN and hold[lit] == S.SOFT_WHITE


async def test_after_the_fill_the_rest_fades_to_soft_white_no_gold(fast):
    """Pete, 2026-11-30: no gold flash; the bulbs still off fade up to a dim white and stay for the hold."""
    c = FakeClient()
    climbing = []
    show = S.Countdown(c, {}, days_left=22, hold=1, on_climb=climbing.append)
    await show.run()
    lit = sum(1 for b in show.band if b < 2)
    assert not any(S.GOLD in f for f in c.frames)
    hold = show._countdown_frame(2)
    assert hold[lit] == S.SOFT_WHITE and hold[0] == S.RED
    fade = [f[lit] for f in c.frames[1 + lit:] if f[0] == S.RED]
    levels = [sum(col) for col in fade[:fade.index(S.SOFT_WHITE) + 1]]
    assert levels[0] < levels[-1] and levels == sorted(levels)  # it rises
    assert climbing == [True, False]


async def test_jingle_file_is_written(tmp_path):
    from custom_components.showhome.sounds import write_jingle
    out = tmp_path / "jingle.wav"
    write_jingle(out)
    import wave
    with wave.open(str(out)) as w:
        assert 25 < w.getnframes() / w.getframerate() < 40


async def test_countdown_closes_with_a_random_christmas_effect_then_restores(fast):
    """Pete, 2026-11-30: after the hold, a random Christmas mode for a minute, then the original preset."""
    c = FakeClient()
    await S.Countdown(c, {}, days_left=22, hold=1).run()
    finale, back = c.calls
    assert finale[0] == "mode" and finale[1] in S.FINALE_EFFECTS
    assert back == ("mode", 6)


async def test_climb_keeps_to_the_clock_when_the_tree_is_slow():
    """Each frame costs real time (two packets); the fill must still end with the jingle, batching bulbs if behind."""
    import time as _time
    c = FakeClient()
    sent, stamps = [], []

    async def slow_pixels(colors):  # a slow tree: every frame takes 0.05 s
        await asyncio.sleep(0.05)
        sent.append(sum(1 for col in colors if col in (S.RED, S.GREEN)))
        stamps.append(_time.monotonic())

    c.set_pixels = slow_pixels
    show = S.Countdown(c, {}, days_left=9, hold=0)
    lit = sum(1 for b in show.band if b < show.lit)
    with patch.object(S, "CLIMB_MAX", 1.0), patch.object(S, "FINALE_SECONDS", 0), \
         patch.object(S, "FADE_SECONDS", 0):
        t0 = _time.monotonic()
        await show.run()
    climb = [n for n in sent[1:] if n][: sent.index(lit) if lit in sent else None]
    assert max(climb) == lit and len(climb) < lit  # caught up by lighting several at once
    assert stamps[sent.index(lit)] - stamps[1] < 1.2  # from the first bulb, the fill took ~1 s, not 188 x 0.05 s


async def test_countdown_signals_when_the_hold_starts(fast):
    """Pete, 2026-11-30: Jasmine's "N more sleeps" comes once the bulbs are lit, so the show says when."""
    c = FakeClient()
    marks = []
    show = S.Countdown(c, {}, days_left=22, hold=1, on_climb=lambda on: marks.append(("climb", on)),
                       on_hold=lambda: marks.append(("hold", len(c.frames))))
    await show.run()
    assert [m[0] for m in marks] == ["climb", "climb", "hold"]
    hold_at = marks[-1][1]
    assert c.frames[hold_at - 1] == show._countdown_frame(show.lit)  # signalled with the full hold frame showing


async def test_countdown_fires_an_event_at_the_hold(hass: HomeAssistant, tree, fast):  # noqa: F811
    await setup(hass)
    events = []
    hass.bus.async_listen("showhome_countdown_holding", events.append)
    with patch.object(T.TreeClient, "set_pixels", new=AsyncMock()):
        await hass.services.async_call("showhome", "countdown", {
            "entity_id": "light.holiday_tree", "days_left": 9, "hold_minutes": 0}, blocking=True)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert len(events) == 1 and events[0].data["days_left"] == 9
