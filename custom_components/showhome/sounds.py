"""An original Christmas chime, synthesised (no recordings): a sleigh-bell shake, then four bell strikes.

Written once into the panel's static folder and served at /showhome_static/chime.wav, so automations
can play it on any media player.
"""
from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path

RATE = 22050
# (relative frequency, amplitude, decay seconds): a church-bell-like set of inharmonic partials
PARTIALS = [(0.5, 0.35, 2.4), (1.0, 1.0, 1.8), (1.183, 0.45, 1.3), (1.506, 0.35, 1.0),
            (2.0, 0.55, 0.9), (2.514, 0.25, 0.6), (2.662, 0.2, 0.5), (3.011, 0.18, 0.4)]
STRIKES = [(0.55, 1046.5), (1.05, 784.0), (1.55, 659.3), (2.05, 523.3)]  # C6 G5 E5 C5, descending
LENGTH = 4.6


def _render() -> list[float]:
    n = int(RATE * LENGTH)
    out = [0.0] * n
    rnd = random.Random(1225)
    # sleigh bells: short bright jingles in the first half second
    for k in range(9):
        start = int(RATE * (0.02 + k * 0.055 + rnd.random() * 0.01))
        f = 3800 + rnd.random() * 1600
        for i in range(int(RATE * 0.09)):
            if start + i >= n:
                break
            t = i / RATE
            env = math.exp(-t * 45)
            out[start + i] += 0.18 * env * (math.sin(2 * math.pi * f * t) + 0.6 * math.sin(2 * math.pi * f * 1.47 * t))
    for at, base in STRIKES:
        start = int(RATE * at)
        for i in range(n - start):
            t = i / RATE
            s = 0.0
            for ratio, amp, decay in PARTIALS:
                s += amp * math.exp(-t / decay) * math.sin(2 * math.pi * base * ratio * t)
            out[start + i] += 0.16 * s * min(1.0, t * 400)  # 2.5 ms attack: no click
    peak = max(abs(v) for v in out) or 1
    fade = int(RATE * 0.3)
    return [v / peak * 0.85 * (min(1.0, (n - i) / fade)) for i, v in enumerate(out)]


def write_chime(path: Path) -> None:
    if path.exists():
        return
    samples = _render()
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(struct.pack("<h", int(v * 32767)) for v in samples))
