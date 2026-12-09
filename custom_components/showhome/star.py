"""The tree-top star's looks (no Home Assistant here; star_link.py sends them).

Pete's Surplife star (Zengge product 253, BLE) has 30 addressable LEDs, LED 1 at the bottom. Through the
lednetwf_ble integration it takes 30 colours plus an animation the star runs by itself, a single colour,
or one of its built-in scenes. It can't be streamed frame by frame and every zone update flickers a
little, so the star changes look a few times per show and matches the tree's mood, not its frames.
"""
from __future__ import annotations

import colorsys
from dataclasses import dataclass

from . import tree as T

RGB = tuple[int, int, int]
LEDS = 30
ZONE_EFFECTS = ("loop_right", "loop_left", "marquee_left", "marquee_right", "back_and_forth", "blink", "breath")

OFF: RGB = (0, 0, 0)
WHITE: RGB = (255, 255, 255)
GOLD: RGB = (255, 170, 30)
WARM_DIM: RGB = (40, 22, 6)
RED: RGB = (255, 0, 0)
GREEN: RGB = (0, 200, 0)
ICE: RGB = (90, 160, 255)
# The star's own twinkle (point by point); its "blink" zone animation flashes the whole star on/off.
FIREFLIES = "Night of fireflies"


@dataclass(frozen=True)
class Look:
    """One thing the star shows: a built-in scene, a single colour, or 30 colours with an animation."""

    colors: tuple[RGB, ...] = ()
    zone_effect: str | None = None
    speed: int = 50
    builtin: str | None = None
    rgb: RGB | None = None


def to255(c: tuple[int, int, int]) -> RGB:
    """The tree's palette colours top out at 0xFE; the star takes 0-255."""
    return tuple(min(255, round(v * 255 / T.COLOR_MAX)) for v in c)


def _fill(pattern: list[RGB]) -> tuple[RGB, ...]:
    return tuple(pattern[i % len(pattern)] for i in range(LEDS))


def stripes(palette: list[RGB], width: int = 3) -> tuple[RGB, ...]:
    return _fill([c for c in palette for _ in range(width)])


def dots(palette: list[RGB], every: int = 3, base: RGB = WARM_DIM) -> tuple[RGB, ...]:
    """Palette colours on every `every`-th LED, warm dim between."""
    out, k = [], 0
    for i in range(LEDS):
        if i % every == 0:
            out.append(palette[k % len(palette)])
            k += 1
        else:
            out.append(base)
    return tuple(out)


def rainbow() -> tuple[RGB, ...]:
    return tuple(tuple(round(v * 255) for v in colorsys.hsv_to_rgb(i / LEDS, 1, 1)) for i in range(LEDS))


def comet(head: RGB, tail: int = 6) -> tuple[RGB, ...]:
    trail = [tuple(round(v * (1 - k / (tail + 1)) ** 2) for v in head) for k in range(tail)]
    return tuple(trail + [OFF] * (LEDS - tail))


def _zones(colors: tuple[RGB, ...], effect: str, speed: int = 50) -> Look:
    return Look(colors=colors, zone_effect=effect, speed=speed)


STAR_SHOWS: dict[str, Look] = {
    "rainbow": _zones(rainbow(), "loop_right", 60),
    "comet": _zones(comet(WHITE, 8), "loop_right", 85),
    "gold": _zones(_fill([GOLD, GOLD, (255, 120, 10)]), "breath", 30),
    "candy": _zones(stripes([RED, WHITE], 3), "loop_right", 45),
    "shimmer": Look(builtin=FIREFLIES),
    "fireworks": Look(builtin="Fantasy Fireworks"),
    "burst": _zones(_fill([WHITE]), "blink", 95),
    "ice": _zones(stripes([ICE, WHITE, (40, 80, 200)], 2), "back_and_forth", 35),
}

# tree effect -> how the star echoes it, given the tree's palette (already 0-255)
_TREE = {
    "Sparkle": lambda p: Look(builtin=FIREFLIES),
    "Twinkle": lambda p: Look(builtin=FIREFLIES),
    "Snow": lambda p: _zones(dots([WHITE, ICE], 3, (10, 14, 30)), "marquee_left", 25),
    "Waves": lambda p: _zones(stripes(p, 3), "loop_right", 40),
    "Snake": lambda p: _zones(stripes(p, 5), "loop_right", 60),
    "Horizontal": lambda p: _zones(stripes(p, 4), "loop_left", 40),
    "Up and down": lambda p: _zones(stripes(p, 3), "back_and_forth", 45),
    "Rainbow": lambda p: STAR_SHOWS["rainbow"],
    "Carnival": lambda p: _zones(rainbow(), "marquee_right", 70),
    "Color band": lambda p: _zones(rainbow(), "loop_left", 45),
    "Alternate": lambda p: _zones(stripes(p, 1), "marquee_left", 50),
    "Fireworks": lambda p: STAR_SHOWS["fireworks"],
    "Steady": lambda p: _zones(stripes(p, 5), "breath", 15),
    "Glow": lambda p: _zones(stripes(p, 5), "breath", 25),
    "Fade": lambda p: _zones(stripes(p, 10), "breath", 40),
}
_STILL = {"Steady", "Glow", "Fade"}  # with a one-colour palette these are just that colour


def look_for_tree(effect: str | None, palette: list[tuple[int, int, int]]) -> Look | None:
    """What the star shows while the tree runs `effect` in `palette` (tree colours, 0-0xFE)."""
    if effect not in _TREE:
        return None
    pal = [to255(c) for c in (palette or T.PALETTES["Christmas"])]
    if effect in _STILL and len(set(pal)) == 1:
        return Look(rgb=pal[0])
    return _TREE[effect](pal)


def look_for_flash(show: str, colors: list[RGB] | None) -> Look | None:
    """The star's part in the tree's short shows (games and moments)."""
    cols = [tuple(c) for c in colors] if colors else [GOLD]
    return {
        "shimmer": STAR_SHOWS["shimmer"],
        "sparkle": STAR_SHOWS["shimmer"],
        "glow": _zones(_fill([cols[0]]), "breath", 30),
        "champion": _zones(stripes(cols, 3), "loop_right", 70),
        "goodbye": _zones(comet(GOLD, 8), "loop_right", 90),
    }.get(show)


def look_for_phase(phase: str, effect: str | None = None, christmas_eve: bool = False) -> Look | None:
    """The star during the countdown: climb, hold, clear, finale (with the tree's closing effect), done."""
    if phase == "climb":
        return _zones(stripes([RED, GREEN], 1), "loop_right", 55)
    if phase == "hold":
        return STAR_SHOWS["rainbow" if christmas_eve else "gold"]
    if phase == "clear":
        return STAR_SHOWS["comet"]
    if phase == "finale":
        return look_for_tree(effect, T.PALETTES["Christmas"])
    return None
