"""The tree-top star's looks: what the star shows for each tree effect, palette, show and countdown phase."""
import pytest

from custom_components.showhome import star as S
from custom_components.showhome import tree as T

CANDY = T.PALETTES["Candy Cane"]
XMAS = T.PALETTES["Christmas"]


def zone_ok(look: S.Look) -> None:
    """A zone look must fit what lednetwf_ble.set_zones accepts."""
    assert look.zone_effect in S.ZONE_EFFECTS
    assert len(look.colors) == S.LEDS
    assert all(len(c) == 3 and all(0 <= v <= 255 for v in c) for c in look.colors)
    assert 1 <= look.speed <= 100


def test_every_tree_effect_has_a_look():
    for fx in T.EFFECTS:
        look = S.look_for_tree(fx.name, XMAS)
        assert look is not None, fx.name
        if look.zone_effect:
            zone_ok(look)


def test_unknown_tree_mode_gives_no_look():
    """A drawing mode or an app-made custom effect: leave the star alone."""
    assert S.look_for_tree(None, XMAS) is None
    assert S.look_for_tree("Something new", XMAS) is None


def test_fireworks_uses_the_stars_own_fireworks():
    assert S.look_for_tree("Fireworks", XMAS).builtin == "Fantasy Fireworks"


def test_sparkles_use_the_stars_fireflies_not_a_whole_star_blink():
    """Pete, 2026-12-08: "blink" flashes the whole star on/off; "Night of fireflies" twinkles point by point."""
    for fx in ("Sparkle", "Twinkle"):
        assert S.look_for_tree(fx, CANDY).builtin == "Night of fireflies"
    assert S.STAR_SHOWS["shimmer"].builtin == "Night of fireflies"
    assert S.look_for_flash("sparkle", None).builtin == "Night of fireflies"


def test_nothing_following_the_tree_blinks_the_whole_star():
    for fx in T.EFFECTS:
        look = S.look_for_tree(fx.name, CANDY)
        assert look.zone_effect != "blink", fx.name


def test_snow_drifts_white_and_ice_points():
    look = S.look_for_tree("Snow", XMAS)
    zone_ok(look)
    assert look.zone_effect.startswith("marquee") and {S.WHITE, S.ICE} <= set(look.colors)


def test_waves_moves_stripes_of_the_palette():
    look = S.look_for_tree("Waves", CANDY)
    zone_ok(look)
    assert look.zone_effect in ("loop_right", "loop_left")
    red, white = (S.to255(c) for c in CANDY)
    assert look.colors[:3] == (red, red, red) and white in look.colors


def test_rainbow_effects_spin_a_rainbow():
    look = S.look_for_tree("Rainbow", XMAS)
    zone_ok(look)
    assert len(set(look.colors)) == S.LEDS  # every LED a different hue


def test_steady_breathes_and_single_colour_palette_is_still():
    look = S.look_for_tree("Steady", XMAS)
    zone_ok(look)
    assert look.zone_effect == "breath"
    classic = S.look_for_tree("Steady", T.PALETTES["Classic"])
    assert classic.rgb == S.to255(T.PALETTES["Classic"][0]) and classic.zone_effect is None


def test_palette_colours_scale_to_255():
    assert S.to255((0xFE, 0, 0x7F)) == (255, 0, 128)


def test_empty_palette_falls_back_to_christmas():
    assert S.look_for_tree("Twinkle", []) == S.look_for_tree("Twinkle", XMAS)


@pytest.mark.parametrize("name", S.STAR_SHOWS)
def test_star_shows_are_valid(name):
    look = S.STAR_SHOWS[name]
    if look.zone_effect:
        zone_ok(look)
    else:
        assert look.builtin or look.rgb


def test_comet_has_a_bright_head_and_a_fading_tail():
    c = S.STAR_SHOWS["comet"].colors
    lit = [sum(x) for x in c if x != S.OFF]
    assert lit == sorted(lit, reverse=True) and len(lit) >= 4 and c.count(S.OFF) >= 15


@pytest.mark.parametrize("show", ["shimmer", "glow", "sparkle", "champion", "goodbye"])
def test_every_tree_flash_show_has_a_star_look(show):
    look = S.look_for_flash(show, [(0, 0, 255)])
    assert look is not None
    if look.zone_effect:
        zone_ok(look)


def test_champion_uses_the_champions_colours():
    look = S.look_for_flash("champion", [(0, 0, 255), (255, 255, 0)])
    assert set(look.colors) == {(0, 0, 255), (255, 255, 0)}


def test_countdown_phases():
    assert S.look_for_phase("climb").colors[:2] == (S.RED, S.GREEN)
    assert S.look_for_phase("hold") == S.STAR_SHOWS["gold"]
    assert S.look_for_phase("hold", christmas_eve=True) == S.STAR_SHOWS["rainbow"]
    assert S.look_for_phase("clear") == S.STAR_SHOWS["comet"]
    assert S.look_for_phase("finale", effect="Fireworks").builtin == "Fantasy Fireworks"
    assert S.look_for_phase("done") is None  # back to following the tree
