"""Holiday ShowHome (Kupoint) light protocol: CSRmesh packets carrying the app's 10-byte commands.

Pure Python, no Home Assistant imports, so it can be tested on its own.
"""
from __future__ import annotations

import hashlib
import hmac
import random
import re
import struct

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# The ShowHome app joins every light to a CSRmesh network with this fixed passphrase.
PASSPHRASE = b"686868"
CHAR_FIRST = "c4edc000-9daf-11e3-8003-00025b000b00"  # first 20 bytes of a packet
CHAR_REST = "c4edc000-9daf-11e3-8004-00025b000b00"  # the remainder
SERVICE_UUID = "0000fef1-0000-1000-8000-00805f9b34fb"
BROADCAST = 0x0000
OPCODE_DATA_BLOCK = 0x73
SOURCE = 0x8000
ALL_TYPES = 0xFFFF

# "LA" + type digit + 6 hex + 4-hex mesh id, e.g. LA6000033EE3B = candy canes, mesh id 0xEE3B.
NAME_RE = re.compile(r"^LA([0-9A-F])[0-9A-F]{6}([0-9A-F]{4})$")
TYPE_NAMES = {
    "1": "Laser", "2": "Spotlight", "4": "Snowflake", "5": "Christmas Lights",
    "6": "Candy Canes", "7": "Rope Lights", "B": "LED Ball", "C": "Tree",
}

# Lists, in the app's order (the index is what goes on the wire).
MODES = ["Steady", "Blink", "Sparkle", "Instead", "Fade", "Rolling", "Waves",
         "Fireworks", "Polar", "Color Band"]  # wire value = index + 1; 0 = off, 255 = on
COLORS = ["Red", "Green", "Blue", "Orange", "Pink", "Aqua", "Gold", "Fuchsia", "Lawn Green",
          "Magenta", "Cyan", "Yellow", "Purple", "White", "Cold White", "Cool White", "Spring",
          "Summer", "Autumn", "Winter", "Christmas", "Valentine's Day", "Independence Day",
          "Thanksgiving", "St. Patrick's Day", "Halloween", "Sun", "Earth", "MultiColor"]
SHOWS = ["Christmas", "Valentine's Day", "Independence Day", "Thanksgiving",
         "St. Patrick's Day", "Halloween", "MultiColor"]
SHOW_MODES = ["Show 1", "Show 2", "Show 3"]  # the app's three show buttons, after the 10 modes
TIMERS = ["Off", "2 hours", "4 hours", "6 hours", "8 hours"]
BRIGHT_LEVELS = 5


def parse_name(name: str | None) -> tuple[str, int] | None:
    """Return (type digit, mesh id) for a ShowHome advertised name, else None."""
    m = NAME_RE.match(name or "")
    return (m.group(1), int(m.group(2), 16)) if m else None


def _network_key(passphrase: bytes) -> bytes:
    return bytes(reversed(hashlib.sha256(passphrase + b"\x00MCP").digest()))[:16]


KEY = _network_key(PASSPHRASE)


def _aes_block(key: bytes, block: bytes) -> bytes:
    enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return enc.update(block) + enc.finalize()


def _ofb(key: bytes, iv: bytes, data: bytes) -> bytes:
    out, stream = bytearray(), iv
    for i in range(0, len(data), 16):
        stream = _aes_block(key, stream)
        out += bytes(a ^ b for a, b in zip(data[i:i + 16], stream))
    return bytes(out)


def mesh_packet(dest: int, data: bytes, seq: int | None = None, key: bytes = KEY,
                src: int = SOURCE) -> bytes:
    """Encrypt one CSRmesh DATA_BLOCK_SEND to `dest` (0 = every light). `src` is for tests."""
    seq_b = (seq if seq is not None else random.randint(1, 0xFFFFFF)).to_bytes(3, "little")
    plain = struct.pack("<HB", dest, OPCODE_DATA_BLOCK) + data
    iv = struct.pack("<3sxH10x", seq_b, src)
    payload = _ofb(key, iv, plain)
    mac = hmac.new(key, struct.pack("<8x3sH", seq_b, src) + payload, hashlib.sha256).digest()
    return seq_b + struct.pack("<H", src) + payload + bytes(reversed(mac))[:8] + b"\xff"


def decrypt_packet(packet: bytes, key: bytes = KEY) -> tuple[int, bytes] | None:
    """Return (source, plaintext) for a valid packet, else None (used by tests)."""
    if len(packet) < 14:
        return None
    seq_b, src, payload, mac = packet[:3], struct.unpack("<H", packet[3:5])[0], packet[5:-9], packet[-9:-1]
    want = bytes(reversed(hmac.new(key, struct.pack("<8x3sH", seq_b, src) + payload, hashlib.sha256).digest()))[:8]
    if want != mac:
        return None
    return src, _ofb(key, struct.pack("<3sxH10x", seq_b, src), payload)


class Commands:
    """Builds the app's 10-byte commands. A 4-bit counter tags each one, as the app does."""

    def __init__(self) -> None:
        self._flag = random.randint(1, 15)

    def _f(self, sub: int) -> int:
        self._flag = self._flag % 15 + 1
        return (self._flag << 4) | sub

    def _cmd(self, sub: int, a: int, b: int, c: int, types: int) -> bytes:
        head = self._f(3)
        return bytes([head, 0, types >> 8, types & 0xFF, (head & 0xF0) | sub, a & 0xFF, b & 0xFF, c & 0xFF, 0, 0])

    def power(self, on: bool, types: int = ALL_TYPES) -> bytes:
        f = self._f(3)
        return bytes([f, 0, types >> 8, types & 0xFF, f, 255 if on else 0, 0, 0, 0, 0])

    def style(self, mode: int, color: int, bright_idx: int, types: int = ALL_TYPES) -> bytes:
        """mode 0-9 (MODES), color 0-28 (COLORS), bright_idx 0-4 (level 1-5)."""
        f = self._f(3)
        return bytes([f, 0, types >> 8, types & 0xFF, f, mode + 1, color, 4 - bright_idx, 0, 0])

    def show(self, slot: int, theme: int, types: int = ALL_TYPES) -> bytes:
        """slot 1-3 (the app's three show buttons), theme 0-6 (SHOWS)."""
        return self._cmd(10, slot, theme, 0, types)

    def query(self, types: int = ALL_TYPES) -> bytes:
        """Ask a set to report in; its reply (from its own mesh ID) confirms it's listening."""
        return self._cmd(2, 0, 0, 0, types)

    def timer(self, idx: int, types: int = ALL_TYPES) -> bytes:
        """idx 0-4 = off / 2 / 4 / 6 / 8 hours."""
        return self._cmd(5, 1, idx * 2, 0, types)
