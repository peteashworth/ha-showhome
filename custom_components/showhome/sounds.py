"""Synthesised sounds (no recordings): an original Christmas chime, and a music-box Jingle Bells.

The chime is a sleigh-bell shake, then four bell strikes. The jingle is the public-domain Jingle Bells
chorus (Pierpont, 1857), about 28 s, as a music box over sleigh bells, for the countdown while the bulbs fill.

Both are written once into the panel's static folder and served at /showhome_static/, so automations
can play them on any media player.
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
    _write(path, _render())


# Jingle Bells chorus in G, (note, beats); quarter note = 1 beat
_G4, _A4, _B4, _C5, _D5 = 392.0, 440.0, 493.88, 523.25, 587.33
_LINE = [(_B4, 1), (_B4, 1), (_B4, 2), (_B4, 1), (_B4, 1), (_B4, 2), (_B4, 1), (_D5, 1), (_G4, 1.5), (_A4, 0.5),
         (_B4, 4), (_C5, 1), (_C5, 1), (_C5, 1.5), (_C5, 0.5), (_C5, 1), (_B4, 1), (_B4, 1), (_B4, 0.5), (_B4, 0.5)]
CHORUS = (_LINE + [(_B4, 1), (_A4, 1), (_A4, 1), (_B4, 1), (_A4, 2), (_D5, 2)]
          + _LINE + [(_D5, 1), (_D5, 1), (_C5, 1), (_A4, 1), (_G4, 4)])
BEAT = 60 / 140
BASS = {_G4: 98.0, _A4: 110.0, _B4: 98.0, _C5: 130.81, _D5: 146.83}  # a low root under each bar


def _add_tone(out: list[float], start: int, freq: float, amp: float, decay: float, partials) -> None:
    for i in range(min(len(out) - start, int(RATE * decay * 4))):
        t = i / RATE
        env = math.exp(-t / decay) * min(1.0, t * 500)
        out[start + i] += amp * env * sum(a * math.sin(2 * math.pi * freq * r * t) for r, a in partials)


def _render_jingle() -> list[float]:
    beats = sum(b for _, b in CHORUS)
    n = int(RATE * (beats * BEAT + 1.5))
    out = [0.0] * n
    rnd = random.Random(2412)
    box = [(1.0, 1.0), (2.0, 0.25), (5.4, 0.12)]  # music-box tine: fundamental, octave, a bright high partial
    at = 0.0
    for note, b in CHORUS:
        _add_tone(out, int(RATE * at * BEAT), note * 2, 0.32, 0.55, box)
        at += b
    for k in range(int(beats)):  # sleigh bells on every beat, a soft low root every bar
        start = int(RATE * k * BEAT)
        for j in range(3):
            _add_tone(out, start + int(RATE * j * 0.018), 4200 + rnd.random() * 1500, 0.05, 0.04, [(1.0, 1.0), (1.47, 0.6)])
        if k % 4 == 0:
            idx, acc = 0, 0.0
            seq = CHORUS
            while idx < len(seq) - 1 and acc + seq[idx][1] <= k:
                acc += seq[idx][1]
                idx += 1
            _add_tone(out, start, BASS.get(seq[idx][0], 98.0), 0.22, 0.9, [(1.0, 1.0), (2.0, 0.3)])
    peak = max(abs(v) for v in out) or 1
    fade = int(RATE * 1.0)
    return [v / peak * 0.8 * min(1.0, (n - i) / fade) for i, v in enumerate(out)]


def write_jingle(path: Path) -> None:
    if path.exists():
        return
    _write(path, _render_jingle())


def _write(path: Path, samples: list[float]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(struct.pack("<h", int(v * 32767)) for v in samples))
