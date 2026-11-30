# Holiday ShowHome Lights for Home Assistant

Local Bluetooth control of **Holiday ShowHome** app lights (candy canes, trees and other sets with Kupoint "LAx" controllers), with no phone needed.

## Features

- **Auto-discovery.** Every ShowHome set in Bluetooth range is found automatically, including ones plugged in later. It works through HA's own Bluetooth or an ESPHome Bluetooth proxy.
- **Entities per set**, laid out like the app.
  - A **light** with on/off, brightness (the app's 5 levels) and an effect. The effects are the app's 10 modes (Steady, Blink, Sparkle, Instead, Fade, Rolling, Waves, Fireworks, Polar and Color Band) plus its three holiday shows, **Show 1–3**.
  - A **Colour** select. With a mode running, it lists the app's 29 colours and palettes. With a show running, it lists the 7 holiday themes (Christmas, Halloween, …). Each show remembers its own theme.
  - As in the app, picking a mode, a colour or a brightness ends a running show.
  - There's no sleep-timer entity. Use HA automations for schedules (for example, on at sunset and off at 11 PM).
- **An "All Holiday Lights" device** that sends one broadcast, so every set changes in sync.

## Install

1. In HACS, open ⋮ → *Custom repositories* and add this repository's URL as an **Integration**.
2. Install **Holiday ShowHome Lights** and restart Home Assistant.
3. The lights show up under *Settings → Devices & services → Discovered*. Click **Add**.

## Notes

- The lights never report their state back, and the app doesn't read it either, so HA shows the last command it sent.
- HA connects only while sending and disconnects after 30 s idle, so the ShowHome phone app keeps working too.
- HA talks to each set over its own Bluetooth connection, because relaying between sets turned out to be unreliable. "All" sends one broadcast for a synced change, then a direct copy to every other set so none are missed.

## How it works

The controllers use Qualcomm CSRmesh. The ShowHome app joins every light to a mesh with the fixed passphrase `686868` and sends 10-byte commands through the CSRmesh data model. See `custom_components/showhome/protocol.py`.

Not affiliated with Holiday ShowHome or Kupoint.
