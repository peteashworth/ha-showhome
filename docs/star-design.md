# Tree-top star: design (2026-12-08)

Pete's Surplife star (Zengge product 253, BLE, 30 addressable LEDs, red/LED 1 at the bottom) is in HA as
`light.tree_star` through the lednetwf_ble custom integration. Pete's brief: patterns that match what the
tree is doing, the star in the shows, star shows of its own; exact frame sync not needed; "have fun with it".

## What the star can do (verified on the device)
- `lednetwf_ble.set_zones` with up to 30 colours and an animation (`loop_right`, `loop_left`,
  `marquee_left`, `marquee_right`, `back_and_forth`, `blink`, `breath`) colours every LED; the star runs
  the animation itself. `static` only reaches 16 LEDs (the integration always sends 16), so still looks
  use a single colour (`light.turn_on rgb_color`) instead.
- ~60 built-in scenes (`light.turn_on effect`), e.g. "Fantasy Fireworks", "Candy Cane".
- No per-frame streaming, and every zone update flickers briefly, so the star changes look a few times
  per show, never per frame.

## Design
- `star.py` (pure, no HA): a `Look` is either a built-in scene, a single colour, or 30 colours plus a
  zone animation and speed. `look_for_tree(effect, palette)` maps every tree effect + palette to a look
  (Twinkle/Sparkle -> the star's "Night of fireflies" (its "blink" zone animation flashes the whole star on/off, Pete 2026-12-08); Snow -> white/ice points drifting; Waves/Snake/Horizontal/Up and down
  -> moving stripes; Rainbow/Carnival/Color band -> spinning rainbow; Fireworks -> "Fantasy Fireworks";
  Steady/Glow/Fade -> breathing palette; Alternate -> marquee). Star shows (`STAR_SHOWS`) and the tree's
  flash shows and countdown phases also map to looks.
- `star_link.py` (HA glue): `StarLink` sends looks to the star entity through HA services. It follows
  the tree (on every tree update; only when the tree's on/effect/palette/brightness changes, debounced)
  unless a show is playing or following is switched off; a show plays its looks, then the star goes back
  to following. If the star entity doesn't exist it does nothing.
- Hooks: `TreeDevice` tells the link about updates, flash shows and countdown phases (new `on_phase`
  callback on `Countdown`: climb, hold, clear, finale, done).
- New: `showhome.star_show` action (rainbow, comet, gold, candy, shimmer, fireworks, burst, ice; optional
  seconds) and `switch.star_follows_tree` (restored across restarts).

## Countdown with the star
climb: red/green chase (the fill's colours) -> hold: gold breath (Christmas Eve: rainbow spin) ->
clear: white comet -> finale: the look matching the tree's random closer -> done: follow the tree.

## Not doing (now)
Per-frame streaming (no protocol for it); full-star still patterns (would need a lednetwf_ble change);
the star's microphone music mode.
