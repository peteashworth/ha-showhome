"""Shows the tree plays from HA: the Christmas countdown, plus the drawing helpers it uses.

Positions come from the Holiday Tree map (front + back). Without a map the string order stands in
for height, since LED 0 is at the bottom.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import random
from collections.abc import Callable

from . import tree as T

_LOG = logging.getLogger(__name__)
RGB = tuple[int, int, int]
OFF: RGB = (0, 0, 0)
WHITE: RGB = (255, 255, 255)
GOLD: RGB = (255, 170, 30)
WARM_DIM: RGB = (22, 12, 4)
SOFT_WHITE: RGB = (70, 70, 62)  # the days still to come, during the countdown hold
RED: RGB = (255, 0, 0)
GREEN: RGB = (0, 200, 0)
FPS = 6
CLIMB_STEP = 0.4  # seconds per bulb while the countdown fills
CLIMB_MAX = 27.4  # ...but the whole fill takes at most this long: the jingle's length (64 beats at 140 bpm)
FADE_STEPS, FADE_SECONDS = 12, 3.0
# the countdown's closer: one of these, in Christmas colours, for FINALE_SECONDS before the tree goes back
FINALE_EFFECTS = {1: "Sparkle", 5: "Snake", 6: "Twinkle", 7: "Fireworks", 10: "Waves", 16: "Color band", 18: "Alternate"}
FINALE_SECONDS = 60

def combine(tree_map: dict, n: int) -> list[dict | None]:
    """One position per bulb as seen from the front: {x, y, back, guess} or None (same as the panel)."""
    front = (tree_map.get("front") or {}).get("points") or []
    back = (tree_map.get("back") or {}).get("points") or []

    def box(pts):
        v = [p for p in pts if p]
        if not v:
            return None
        xs, ys = [p[0] for p in v], [p[1] for p in v]
        return min(xs), min(ys), (max(xs) - min(xs)) or 1, (max(ys) - min(ys)) or 1

    fb, bb = box(front) or box(back), box(back)
    out: list[dict | None] = [None] * n
    def strength(p):
        return p[2] if len(p) > 2 else None

    for i in range(n):
        f = front[i] if i < len(front) else None
        b = back[i] if i < len(back) else None
        # Seen from both sides? It's on the side that saw it brighter (shining through the branches is dimmer).
        if f and b and strength(f) is not None and strength(b) is not None and strength(b) > strength(f):
            f = None
        if f:
            out[i] = {"x": f[0], "y": f[1], "back": False}
        elif b and fb and bb:
            out[i] = {"x": fb[0] + (1 - (back[i][0] - bb[0]) / bb[2]) * fb[2],
                      "y": fb[1] + (back[i][1] - bb[1]) / bb[3] * fb[3], "back": True}
    for i in range(n):
        if out[i]:
            continue
        a, b = i - 1, i + 1
        while a >= 0 and not out[a]:
            a -= 1
        while b < n and not out[b]:
            b += 1
        if a >= 0 and b < n and b - a < 12:
            t = (i - a) / (b - a)
            out[i] = {"x": out[a]["x"] + (out[b]["x"] - out[a]["x"]) * t,
                      "y": out[a]["y"] + (out[b]["y"] - out[a]["y"]) * t,
                      "back": out[a]["back"] and out[b]["back"], "guess": True}
    return out


def bands(n: int, count: int) -> list[int]:
    """Band (0 = bottom) for every bulb: equal runs of the string from the plug end, which is wrapped bottom to top.

    Not from the camera map: on the real tree it was too noisy (reflections and camera lag).
    """
    return [min(count - 1, i * count // n) for i in range(n)]


def scale(c: RGB, f: float) -> RGB:
    return tuple(int(v * f) for v in c)


class Countdown:
    """The 7 PM show: fill bulb by bulb to today, fade the days to come to soft white, hold, clear, a random
    Christmas effect for a minute, then back to what the tree was doing."""

    def __init__(self, client: T.TreeClient, tree_map: dict, days_left: int, total: int = 24,
                 hold: float = 300, on_done: Callable[[], None] | None = None,
                 on_climb: Callable[[bool], None] | None = None,
                 on_hold: Callable[[], None] | None = None,
                 on_phase: Callable[..., None] | None = None) -> None:
        self.c, self.n = client, T.LIGHTS
        self.on_phase = on_phase or (lambda _phase, _effect=None: None)  # climb/hold/clear/finale/done (the star)
        self.on_climb = on_climb or (lambda _climbing: None)
        self.on_hold = on_hold or (lambda: None)
        self.total = total
        self.days = max(0, days_left)
        self.lit = max(0, min(total, total - self.days))
        self.band = bands(self.n, total)
        self.hold = hold
        self.on_done = on_done

    def _countdown_frame(self, upto: int, dim: float = 1.0) -> list[RGB]:
        return [scale(RED if i % 2 == 0 else GREEN, dim) if self.band[i] < upto else SOFT_WHITE
                for i in range(self.n)]

    async def _show(self, frame: list[RGB], seconds: float = 0) -> None:
        await self.c.set_pixels(frame)
        if seconds:
            await asyncio.sleep(seconds)

    async def run(self) -> None:
        st = self.c.state
        before = dict(on=st.on, mode=st.effect)
        cancelled = False
        _LOG.info("Countdown: %s days left, %s of %s bands, hold %ss (tree was %s, effect %s)",
                  self.days, self.lit, self.total, self.hold, "on" if st.on else "off", st.mode)
        try:
            self.on_phase("climb")
            await self._show([OFF] * self.n, 0.8)
            # climb: one bulb at a time from the plug end, red/green alternating; slow, but at most ~30 s
            lit = sum(1 for b in self.band if b < self.lit)
            frame = [OFF] * self.n
            if lit:
                # paced by the clock, so the fill ends with the jingle even though each frame takes the
                # tree a moment: bulb i is due at (i + 1) / lit of the way; if behind, light all that are due
                duration = min(CLIMB_STEP * lit, CLIMB_MAX)
                loop = asyncio.get_running_loop()
                start, done = loop.time(), 0
                self.on_climb(True)
                while done < lit:
                    due = max(done + 1, min(lit, int((loop.time() - start) / duration * lit)))
                    for i in range(done, due):
                        frame[i] = RED if i % 2 == 0 else GREEN
                    done = due
                    await self.c.set_pixels(list(frame))
                    wait = start + duration * (done + 1) / lit - loop.time()
                    if done < lit and wait > 0:
                        await asyncio.sleep(wait)
                self.on_climb(False)
            # the days still to come fade up to a soft white
            for k in range(1, FADE_STEPS + 1):
                await self._show(frame[:lit] + [scale(SOFT_WHITE, k / FADE_STEPS)] * (self.n - lit),
                                 FADE_SECONDS / FADE_STEPS)
            if self.days == 0:  # Christmas Eve: the whole tree sparkles
                for _ in range(FPS * 12):
                    await self._show([random.choice((RED, GREEN, WHITE, GOLD)) if random.random() < 0.6
                                      else WARM_DIM for _ in range(self.n)], 1 / FPS)
            _LOG.debug("Countdown: holding")
            self.on_phase("hold")
            await self._show(self._countdown_frame(self.lit))
            self.on_hold()  # the day is lit: time for "N more sleeps"
            await asyncio.sleep(self.hold)
            _LOG.debug("Countdown: clearing")
            self.on_phase("clear")
            # clear away from the top down
            for b in range(self.total - 1, -1, -1):
                frame = self._countdown_frame(self.lit)
                for i in range(self.n):
                    if self.band[i] >= b:
                        frame[i] = OFF
                await self._show(frame, 0.12)
            fx = random.choice(list(FINALE_EFFECTS))
            _LOG.debug("Countdown: closing with %s", FINALE_EFFECTS[fx])
            await self.c.set_mode(fx, colors=T.PALETTES["Christmas"])
            self.on_phase("finale", FINALE_EFFECTS[fx])
            await asyncio.sleep(FINALE_SECONDS)
        except asyncio.CancelledError:
            cancelled = True  # someone changed the tree meanwhile: leave their change alone
            _LOG.info("Countdown stopped early (the tree was changed)")
            raise
        except Exception:
            _LOG.exception("Countdown failed")
            raise
        finally:
            try:
                if not cancelled:
                    await self._restore(before)
            finally:  # even if the restore is cancelled or fails: the star and HA must hear the show ended
                self.on_phase("done")
                if self.on_done:
                    self.on_done()

    async def _restore(self, before: dict) -> None:
        _LOG.info("Countdown done: back to effect %s (%s)", before["mode"], "on" if before["on"] else "off")
        await restore(self.c, before)


async def restore(client: T.TreeClient, before: dict) -> None:
    """Put the tree's effect (and on/off) back after a show."""
    try:
        await client.set_mode(before["mode"])
        if not before["on"]:
            await client.power(False)
    except T.TreeError as err:
        _LOG.warning("Couldn't put the tree back after a show: %s", err)


class Flash:
    """Short shows for games and moments: shimmer, glow, sparkle, champion, goodbye. Then the tree goes back."""

    SHOWS = ("shimmer", "glow", "sparkle", "champion", "goodbye")

    def __init__(self, client: T.TreeClient, tree_map: dict, show: str,
                 colors: list[RGB] | None = None, seconds: float | None = None) -> None:
        self.c, self.n, self.show = client, T.LIGHTS, show
        self.colors = colors or [GOLD]
        self.seconds = seconds
        self.band = bands(self.n, 24)

    async def _frame(self, frame: list[RGB], wait: float) -> None:
        await self.c.set_pixels(frame)
        await asyncio.sleep(wait)

    async def _sparkles(self, seconds: float, base: list[RGB] | None, palette: tuple) -> None:
        for _ in range(int(seconds * FPS)):
            await self._frame([random.choice(palette) if random.random() < 0.25 else (base[i] if base else WARM_DIM)
                               for i in range(self.n)], 1 / FPS)

    async def run(self) -> None:
        st = self.c.state
        before = dict(on=st.on, mode=st.effect)
        cancelled = False
        try:
            if self.show == "shimmer":
                await self._sparkles(self.seconds or 4, None, (WHITE, GOLD))
            elif self.show == "sparkle":
                await self._sparkles(self.seconds or 5, None, (GOLD, WHITE))
            elif self.show == "glow":
                await self._frame([self.colors[0]] * self.n, self.seconds or 4)
            elif self.show == "champion":
                cols = self.colors
                for b in range(24):  # fill from the bottom in the champion's colour(s)
                    await self._frame([cols[self.band[i] % len(cols)] if self.band[i] <= b else OFF
                                       for i in range(self.n)], 0.15)
                await asyncio.sleep(self.seconds or 20)
            elif self.show == "goodbye":  # a gold comet up the string, faster each lap, then the top flashes
                for lap, step in enumerate((6, 10, 16)):
                    for head in range(0, self.n + 12, step):
                        await self._frame([GOLD if head - 12 <= i <= head else OFF for i in range(self.n)], 0.04)
                for k in range(6):
                    await self._frame([WHITE if k % 2 == 0 and self.band[i] >= 21 else OFF
                                       for i in range(self.n)], 0.3)
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if not cancelled:
                await restore(self.c, before)


def days_until(target: dt.date, today: dt.date) -> int:
    return (target - today).days
