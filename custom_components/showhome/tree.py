"""Holiday ShowHome Wi-Fi lights (trees and Ultimate Strings): local UDP protocol and client.

The "Holiday ShowHome" app talks to these Espressif controllers on UDP 9529. Packets are AES-128-ECB
with the app's fixed key code "123"; a session token from the device has to be in every command.
See PROTOCOL notes in the repository for the byte layout.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import random
import socket
from dataclasses import dataclass, field

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_LOG = logging.getLogger(__name__)

PORT = 9529
KEY = b"123".ljust(16, b"\0")
OK = b"\x64\xc8"
TIMEOUT = 2.0
ATTEMPTS = 3
PRODUCT = 1

CMD_STATUS = 1
CMD_MODE_STATUS = 2
CMD_SWITCH = 16
CMD_MODE_COLOR = 19
CMD_SECTIONS = 40  # up to 35 x [begin hi/lo, end hi/lo, R, G, B]: set LED ranges, live
CMD_PIXELS_A = 43  # RGB for LEDs 0-199
CMD_PIXELS_B = 44  # RGB for LEDs 200-
PIXELS_PER_PACKET = 200
SECTIONS_PER_PACKET = 35
LIGHTS = 301  # the "300-light" Ultimate String really has 301 (0 at the plug end, 300 at the far end)

LEVELS = 5  # brightness and speed are 0-4 in the app
COLOR_MAX = 0xFE  # the app never sends 0xFF


@dataclass(frozen=True)
class Effect:
    mode: int
    name: str
    bright: bool  # which settings the effect uses (the app's layMode bits)
    speed: bool
    option: str | None  # the effect-specific slider's title, if it has one
    colors: int  # how many colours it takes (0 = picks its own)


def _fx(mode: int, lay: int, option: str, name: str, colors: int) -> Effect:
    return Effect(mode, name, bool(lay & 8), bool(lay & 4), option if lay & 2 else None, colors)


# defaultTreeInfo300 from the app (300-light tree / Ultimate String)
EFFECTS = [
    _fx(0, 9, "", "Steady", 15), _fx(1, 15, "Twinkles", "Sparkle", 15),
    _fx(2, 14, "Color depth", "Rainbow", 0), _fx(3, 13, "", "Fade", 15),
    _fx(4, 13, "", "Snow", 1), _fx(5, 15, "Stripe length", "Snake", 15),
    _fx(6, 15, "Twinkles", "Twinkle", 15), _fx(7, 13, "", "Fireworks", 15),
    _fx(9, 15, "Stripe width", "Horizontal", 15), _fx(10, 15, "Waves width", "Waves", 15),
    _fx(11, 13, "", "Up and down", 15), _fx(15, 13, "", "Glow", 15),
    _fx(16, 14, "Stripe width", "Color band", 0), _fx(17, 12, "Color depth", "Carnival", 0),
    _fx(18, 12, "", "Alternate", 0),
]
EFFECT_BY_MODE = {e.mode: e for e in EFFECTS}
EFFECT_BY_NAME = {e.name: e for e in EFFECTS}

W, WW = (0xFE, 0xFE, 0xFE), (0xFE, 0xA0, 0x40)
R, G, B = (0xFE, 0, 0), (0, 0xFE, 0), (0, 0, 0xFE)
PALETTES: dict[str, list[tuple[int, int, int]]] = {
    "Christmas": [R, G],
    "Classic": [WW],
    "Candy Cane": [R, W],
    "Multicolor": [R, G, B, (0xFE, 0xA0, 0), (0xA0, 0, 0xFE)],
    "Winter": [(0x60, 0xA0, 0xFE), W],
    "Halloween": [(0xFE, 0x50, 0), (0x80, 0, 0xFE)],
    "Patriotic": [R, W, B],
    "Thanksgiving": [(0xFE, 0x60, 0), (0xC0, 0x30, 0), (0xFE, 0xB0, 0)],
    "Valentine's": [R, (0xFE, 0x40, 0x90), W],
    "St. Patrick's": [G, (0x60, 0xFE, 0x20), W],
    "Cool White": [W],
}


def crc8(data: bytes) -> int:
    c = 0
    for b in data:
        c ^= b
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
    return c


def _aes(data: bytes, encrypt: bool) -> bytes:
    c = Cipher(algorithms.AES(KEY), modes.ECB())
    op = c.encryptor() if encrypt else c.decryptor()
    return op.update(data) + op.finalize()


def encrypt(plain: bytes) -> bytes:
    return _aes(plain + b"\0" * (-len(plain) % 16), True)


def decrypt_reply(packet: bytes) -> bytes | None:
    """Plaintext of a reply, or None if it isn't one."""
    if len(packet) < 48 or packet[0] != 0x51:
        return None
    n = int.from_bytes(packet[44:46], "little")
    body = packet[46:-2]
    if packet[1] == 0:  # discovery replies are not encrypted
        return body[:n]
    if not body or len(body) % 16:
        return None
    return _aes(body, False)[:n]


def tree_command(cmd: int, data: bytes, flag: int) -> bytes:
    """The app's wifiTreeCmd(DeviceTreeCmd(...)) framing."""
    d = bytearray([PRODUCT, 1, 0, flag, 0, cmd, len(data) & 0xFF, len(data) >> 8]) + data
    x = d[0]
    for i in range(1, len(d)):
        if i != 4:
            x ^= d[i]
    d[4] = x
    return bytes([2, 0x61, flag, 0, len(d) & 0xFF, len(d) >> 8]) + bytes(d)


def build_packet(seq: int, mac: bytes, client: bytes, token: bytes, inner_body: bytes) -> bytes:
    inner = bytes([0x44, 0x01, seq, 0, 0, 0, 0, 0]) + inner_body
    ct = encrypt(inner)
    head = (bytes([0x51, 0x01, seq, crc8(ct), 0x01, 0x00]) + client[:2] + token
            + bytes.fromhex("01000000000200000001") + mac
            + bytes.fromhex("01010000000000000000" "0a11") + client[2:6])
    return head + len(inner).to_bytes(2, "little") + ct + b"\0\0"


DISCOVER = bytes.fromhex(
    "51010087" + "00" * 40 + "0e00" + "8fa6e8e39636d74f0b7e94c363c00cd3" + "0000")


def parse_discovery(packet: bytes) -> tuple[str, str] | None:
    """(mac, ip) from a device's discovery reply."""
    p = decrypt_reply(packet)
    if not p or p[:2] != OK or len(p) < 27:
        return None
    mac, ip = p[21:27], p[27:].split(b"\0")[0].decode(errors="ignore")
    try:
        ipaddress.ip_address(ip)
    except ValueError:
        return None
    return mac.hex(":"), ip


@dataclass
class TreeState:
    on: bool = False
    mode: int = 0  # what the tree reports: an effect, or a drawing mode after pixels/sections
    effect: int = 0  # the last real effect, which is what "back to normal" means
    speed: dict[int, int] = field(default_factory=dict)
    bright: dict[int, int] = field(default_factory=dict)
    option: dict[int, int] = field(default_factory=dict)
    colors: dict[int, list[tuple[int, int, int]]] = field(default_factory=dict)


class TreeError(Exception):
    """The tree didn't answer or refused the command."""


class _Proto(asyncio.DatagramProtocol):
    def __init__(self, client: TreeClient) -> None:
        self.client = client

    def datagram_received(self, data: bytes, addr) -> None:
        self.client._received(data)


class TreeClient:
    """One tree on the LAN. Commands are serialised; the session is reopened when it lapses."""

    def __init__(self, host: str, mac: str) -> None:
        self.host = host
        self.mac = bytes.fromhex(mac.replace(":", ""))
        self.client = random.randbytes(6)
        self.token = b"\0\0\0\0"
        self.firmware: str | None = None
        self.state = TreeState()
        self._seq = random.randint(1, 200)
        self._flag = random.randint(1, 200)
        self._lock = asyncio.Lock()
        self._transport: asyncio.DatagramTransport | None = None
        self._waiting: dict[int, asyncio.Future[bytes]] = {}

    # ---- transport ----
    async def _ensure_transport(self) -> None:
        if self._transport is None or self._transport.is_closing():
            loop = asyncio.get_running_loop()
            self._transport, _ = await loop.create_datagram_endpoint(
                lambda: _Proto(self), local_addr=("0.0.0.0", 0), family=socket.AF_INET)

    def _received(self, data: bytes) -> None:
        p = decrypt_reply(data)
        if p and len(p) > 2 and (fut := self._waiting.get(p[2])) and not fut.done():
            fut.set_result(p)

    async def _xfer(self, inner_body: bytes) -> bytes:
        await self._ensure_transport()
        self._seq = self._seq % 255 + 1
        seq = self._seq
        fut: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
        self._waiting[seq] = fut
        try:
            self._transport.sendto(
                build_packet(seq, self.mac, self.client, self.token, inner_body), (self.host, PORT))
            return await asyncio.wait_for(fut, TIMEOUT)
        finally:
            self._waiting.pop(seq, None)

    async def _open_session(self) -> None:
        self.token = b"\0\0\0\0"
        r = await self._xfer(b"\x30")
        if r[:2] != OK or len(r) < 13:
            raise TreeError(f"session refused: {r[:2].hex()}")
        self.token = r[9:13]
        v = await self._xfer(b"\x10\xff" + bytes.fromhex("02010100000000"))
        self.firmware = v[10:].split(b"\0")[0].decode(errors="ignore") or None
        _LOG.debug("Tree %s session %s, firmware %s", self.host, self.token.hex(), self.firmware)

    async def _command(self, cmd: int, data: bytes = b"") -> bytes:
        """Send a tree command; returns the device's tree-command reply (empty for plain acks)."""
        async with self._lock:
            last: Exception | None = None
            for _attempt in range(ATTEMPTS):
                try:
                    if self.token == b"\0\0\0\0":
                        await self._open_session()
                    self._flag = self._flag % 255 + 1
                    r = await self._xfer(b"\x10\xff" + tree_command(cmd, data, self._flag) + b"\0")
                    if r[:2] == OK:
                        return r[10:]
                    last = TreeError(f"refused: {r[:2].hex()}")
                except (TimeoutError, asyncio.TimeoutError, OSError) as err:
                    last = err
                self.token = b"\0\0\0\0"  # lapsed or refused: start a new session next try
            raise TreeError(f"No answer from the tree at {self.host}: {last}")

    async def close(self) -> None:
        if self._transport:
            self._transport.close()
            self._transport = None

    # ---- high level ----
    async def refresh(self) -> TreeState:
        r = await self._command(CMD_STATUS, bytes([0x0C, 0x10, 0x1B]))
        if len(r) >= 10 and r[5] == 0x81:
            m = r[8]
            if m == 0xF0:
                m = r[9] | 0x80
            self.state.on, self.state.mode = not (m & 0x80), m & 0x1F
            if self.state.mode in EFFECT_BY_MODE:
                self.state.effect = self.state.mode
        await self.refresh_mode(self.state.mode)
        return self.state

    async def refresh_mode(self, mode: int) -> None:
        r = await self._command(CMD_MODE_STATUS, bytes([mode]))
        if len(r) >= 16 and r[5] == 0x82:
            m = r[8] & 0x1F
            self.state.speed[m], self.state.bright[m], self.state.option[m] = r[9], r[10], r[11]
            n = r[15]
            self.state.colors[m] = [tuple(r[16 + i * 3:19 + i * 3]) for i in range(n)
                                    if len(r) >= 19 + i * 3]

    async def power(self, on: bool) -> None:
        await self._command(CMD_SWITCH, bytes([1 if on else 0]))
        self.state.on = on

    async def set_mode(self, mode: int, *, speed: int | None = None, bright: int | None = None,
                       option: int | None = None,
                       colors: list[tuple[int, int, int]] | None = None) -> None:
        s = self.state
        if mode not in s.colors:
            try:
                await self.refresh_mode(mode)
            except TreeError:
                pass
        speed = s.speed.get(mode, 2) if speed is None else speed
        bright = s.bright.get(mode, 4) if bright is None else bright
        option = s.option.get(mode, 5) if option is None else option
        colors = s.colors.get(mode) or [W] if colors is None else colors
        cap = [min(c, COLOR_MAX) for rgb in colors for c in rgb]
        data = bytes([mode, speed, bright, option, len(colors)]) + bytes(cap)
        await self._command(CMD_MODE_COLOR, data)
        if not s.on:
            await self._command(CMD_SWITCH, b"\x01")
        s.on, s.mode = True, mode
        if mode in EFFECT_BY_MODE:
            s.effect = mode
        s.speed[mode], s.bright[mode], s.option[mode], s.colors[mode] = speed, bright, option, list(colors)


    # ---- per-LED (live; the tree shows these until an effect is chosen again) ----
    async def set_pixels(self, colors: list[tuple[int, int, int]]) -> None:
        """One colour per LED, from LED 0 up (shorter lists leave the rest as they are)."""
        flat = bytes(min(c, COLOR_MAX) for rgb in colors for c in rgb)
        n = PIXELS_PER_PACKET * 3
        await self._command(CMD_PIXELS_A, flat[:n])
        if len(flat) > n:
            await self._command(CMD_PIXELS_B, flat[n:])
        self.state.on = True

    async def set_sections(self, sections: list[tuple[int, int, tuple[int, int, int]]]) -> None:
        """[(first LED, last LED, rgb)], applied in order.

        Unreliable on firmware 0.2.22: at first two ranges per packet took effect, later only the first
        (the tree went dark instead of lighting one bulb). Mapping and drawing use set_pixels instead.
        """
        for i in range(0, len(sections), SECTIONS_PER_PACKET):
            data = bytearray()
            for first, last, rgb in sections[i:i + SECTIONS_PER_PACKET]:
                data += bytes([first >> 8, first & 0xFF, last >> 8, last & 0xFF])
                data += bytes(min(c, COLOR_MAX) for c in rgb)
            await self._command(CMD_SECTIONS, bytes(data))
        self.state.on = True


async def discover(timeout: float = 3.0) -> dict[str, str]:
    """Broadcast like the app does; returns {mac: ip} for every tree that answers."""
    found: dict[str, str] = {}
    loop = asyncio.get_running_loop()

    class P(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr) -> None:
            if (hit := parse_discovery(data)):
                found[hit[0]] = hit[1]

    transport, _ = await loop.create_datagram_endpoint(
        P, local_addr=("0.0.0.0", 0), family=socket.AF_INET, allow_broadcast=True)
    try:
        for _ in range(3):
            transport.sendto(DISCOVER, ("255.255.255.255", PORT))
            await asyncio.sleep(timeout / 3)
    finally:
        transport.close()
    return found
