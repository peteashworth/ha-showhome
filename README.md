# Holiday ShowHome Lights for Home Assistant

Local control of **Holiday ShowHome** lights, with no phone or cloud needed:

- **Bluetooth sets** from the *ShowHome* app (candy canes and other sets with Kupoint "LAx" controllers)
- **Wi-Fi trees and Ultimate Strings** from the *Holiday ShowHome* app

## Features

- **Auto-discovery.** Every ShowHome set in Bluetooth range is found automatically, including ones plugged in later. It works through HA's own Bluetooth or an ESPHome Bluetooth proxy.
- **Entities per set**, laid out like the app.
  - A **light** with on/off, brightness (the app's 5 levels) and an effect. The effects are the app's 10 modes (Steady, Blink, Sparkle, Instead, Fade, Rolling, Waves, Fireworks, Polar and Color Band) plus its three holiday shows, **Show 1–3**.
  - A **Color** select. With a mode running, it lists the app's 29 colors and palettes. With a show running, it lists the 7 holiday themes (Christmas, Halloween, …). Each show remembers its own theme.
  - As in the app, picking a mode, a color or a brightness ends a running show.
  - There's no sleep-timer entity. Use HA automations for schedules (for example, on at sunset and off at 11 PM).
- **An "All Holiday Lights" device** that sends one broadcast, so every set changes in sync.

### Wi-Fi trees and strings

- **Found automatically** on your network, the same way the app finds them. HA follows a tree if its IP address changes.
- **The tree reports its real state**, so HA shows what it's actually doing, including changes made in the app.
- **Entities per tree:**
  - A **light** with on/off, brightness, a colour picker, and the 15 effects: Steady, Sparkle, Rainbow, Fade, Snow, Snake, Twinkle, Fireworks, Horizontal, Waves, Up and down, Glow, Color band, Carnival and Alternate.
  - A **Palette** select with presets: Christmas, Classic, Candy Cane, Multicolor, Winter, Halloween, Patriotic, Thanksgiving, Valentine's, St. Patrick's and Cool White.
  - **Speed** and **Effect detail** sliders. Effect detail sets the twinkle count, stripe width and so on, depending on the effect.
- **Setup:** the tree must first be set up with the Holiday ShowHome app and joined to your Wi-Fi. If pairing hangs, turn off cellular data on the phone during setup.

## Install

1. In HACS, open ⋮ → *Custom repositories* and add this repository's URL as an **Integration**.
2. Install **Holiday ShowHome Lights** and restart Home Assistant.
3. The lights show up under *Settings → Devices & services → Discovered*. Click **Add**.

## Notes

- The lights never report their state back, and the app doesn't read it either, so HA shows the last command it sent.
- HA connects only while sending and disconnects after 30 s idle, so the ShowHome phone app keeps working too.
- HA talks to each set over its own Bluetooth connection, because relaying between sets turned out to be unreliable. "All" sends one broadcast for a synced change, then a direct copy to every other set so none are missed.

## How it works

- **Wi-Fi trees:** these talk to the app over UDP port 9529, using a session token and AES-128 with the app's fixed key code. See `custom_components/showhome/tree.py`.


The controllers use Qualcomm CSRmesh. The ShowHome app joins every light to a mesh with the fixed passphrase `686868` and sends 10-byte commands through the CSRmesh data model. See `custom_components/showhome/protocol.py`.

Not affiliated with Holiday ShowHome or Kupoint.


## Tree-top star (0.7.0)

If a `light.tree_star` exists (a Surplife/Zengge BLE star through the
[lednetwf_ble](https://github.com/8none1/lednetwf_ble) integration), it plays along with the tree:

- **Follows the tree.** When the tree's effect, palette, brightness or power changes, the star switches
  to a matching 30-LED animation (e.g. Twinkle and Sparkle -> the star's "Night of fireflies" twinkle, Waves -> moving stripes,
  Fireworks -> the star's own fireworks). Turn this off with `switch.star_follows_tree`.
- **Joins the shows.** The countdown (red/green chase while the tree fills, gold while it holds, a
  comet while it clears, then the finale's look) and the short tree shows.
- **Star shows of its own:** `showhome.star_show` with `show` = rainbow, comet, gold, candy, shimmer,
  fireworks, burst or ice and `seconds` (0 = until the tree next changes).

The star runs each animation itself; it can't be streamed frame by frame. Design notes in
`docs/star-design.md`.
