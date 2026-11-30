"""The light mesh: tracks which ShowHome sets are plugged in and sends commands to them.

Sets can relay for each other, but not reliably, so commands go straight to the target set.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback

from . import protocol as P

_LOG = logging.getLogger(__name__)
IDLE_DISCONNECT = 30  # seconds; frees the proxy slot so the phone app can still connect
SEEN_TIMEOUT = 300  # a set not heard from for this long is shown as unavailable
ADVERT_MAX_AGE = 60  # older adverts may be a previous power-up's address
REPEATS = 3  # the lights never acknowledge and relayed mesh messages get lost, so repeat
REPEAT_GAP = 0.3
SETTLE = 0.5  # the first packets right after connecting are sometimes dropped


@dataclass
class LightState:
    """What we last told a set (the lights can't report their own state)."""

    on: bool = True
    mode: int = 0
    color: int = 20  # Christmas
    bright: int = 4  # level 5
    show_slot: int = 0  # 0 = no show, else 1-3
    show_themes: list[int] = field(default_factory=lambda: [0, 0, 0])  # per show slot (SHOWS)


@dataclass
class LightSet:
    mesh_id: int
    type_digit: str
    name: str
    address: str | None = None
    last_seen: float = 0.0
    state: LightState = field(default_factory=LightState)

    @property
    def present(self) -> bool:
        return time.monotonic() - self.last_seen < SEEN_TIMEOUT


class ShowHomeMesh:
    def __init__(self, hass: HomeAssistant, known: dict[str, dict]) -> None:
        self.hass = hass
        self.sets: dict[int, LightSet] = {}
        for key, info in known.items():
            mesh_id = int(key, 16)
            self.sets[mesh_id] = LightSet(mesh_id, info["type"], info["name"])
        self.all_state = LightState()
        self.cmd = P.Commands()
        self._client: BleakClientWithServiceCache | None = None
        self._client_id: int | None = None
        self._lock = asyncio.Lock()
        self._idle: asyncio.TimerHandle | None = None
        self._listeners: list[Callable[[], None]] = []
        self.on_new_set: Callable[[LightSet], None] | None = None

    # ---- presence ----
    @callback
    def seen(self, info: bluetooth.BluetoothServiceInfoBleak) -> None:
        parsed = P.parse_name(info.name)
        if not parsed:
            return
        type_digit, mesh_id = parsed
        s = self.sets.get(mesh_id)
        if s is None:
            label = P.TYPE_NAMES.get(type_digit, "ShowHome Light")
            s = self.sets[mesh_id] = LightSet(mesh_id, type_digit, f"{label} {mesh_id:04X}")
            _LOG.info("Found new ShowHome set %s (%s)", s.name, info.name)
            if self.on_new_set:
                self.on_new_set(s)
        if info.time <= s.last_seen:
            return  # an older (possibly previous power-up's) advert
        was = s.present
        s.address, s.last_seen = info.address, info.time
        if not was:
            self.notify()

    @callback
    def refresh_presence(self) -> None:
        """Catch sets HA still has cached adverts for; also flips stale sets to unavailable."""
        for info in bluetooth.async_discovered_service_info(self.hass, connectable=True):
            if P.parse_name(info.name):
                self.seen(info)
        self.notify()

    @property
    def any_present(self) -> bool:
        return any(s.present for s in self.sets.values())

    # ---- listeners ----
    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    @callback
    def notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    # ---- sending ----
    async def send(self, dest: int, *datas: bytes) -> None:
        """Send to one set, or to every set for dest 0.

        Relaying between sets is unreliable, so a unicast goes over a connection to that set
        itself, and a broadcast is followed by a direct copy to each set that didn't carry it.
        """
        async with self._lock:
            if dest != P.BROADCAST:
                await self._send_via(dest, dest, datas)
            else:
                via = await self._send_via(None, dest, datas)
                for s in list(self.sets.values()):
                    if s.present and s.mesh_id != via:
                        try:
                            await self._send_via(s.mesh_id, s.mesh_id, datas)
                        except (BleakError, TimeoutError, asyncio.TimeoutError) as err:
                            _LOG.debug("Direct copy to %04X failed: %s", s.mesh_id, err)
            self._arm_idle()

    async def _send_via(self, target: int | None, dest: int, datas: tuple[bytes, ...]) -> int | None:
        """Connect to `target` (or the strongest set) and send; returns the mesh ID used."""
        for attempt in range(2):
            try:
                client = await self._connect(target)
                for data in datas:
                    for _ in range(REPEATS):
                        pkt = P.mesh_packet(dest, data)  # fresh sequence number each time
                        # Unconfirmed writes: the two halves must arrive back to back
                        await client.write_gatt_char(P.CHAR_FIRST, pkt[:20], response=False)
                        await client.write_gatt_char(P.CHAR_REST, pkt[20:], response=False)
                        _LOG.debug("Sent to %04X: %s", dest, data.hex())
                        await asyncio.sleep(REPEAT_GAP)
                return self._client_id
            except (BleakError, TimeoutError, asyncio.TimeoutError) as err:
                _LOG.debug("Send failed (attempt %s): %s", attempt + 1, err)
                await self._disconnect()
                if attempt:
                    raise
        return None

    def _pick(self, target: int | None):
        """The advert to connect to: the target set if we can hear it, else the strongest set.

        A set takes a new random address every power-up and HA keeps the old one cached for a
        while, so only the most recent advert per set counts, and stale ones are ignored.
        """
        now = time.monotonic()
        latest: dict[int, bluetooth.BluetoothServiceInfoBleak] = {}
        for info in bluetooth.async_discovered_service_info(self.hass, connectable=True):
            parsed = P.parse_name(info.name)
            if not parsed or now - info.time > ADVERT_MAX_AGE:
                continue
            prev = latest.get(parsed[1])
            if prev is None or info.time > prev.time:
                latest[parsed[1]] = info
        if target is not None and target in latest:
            return latest[target]
        return max(latest.values(), key=lambda i: i.rssi, default=None)

    async def _connect(self, target: int | None = None) -> BleakClientWithServiceCache:
        if self._client and self._client.is_connected and target in (None, self._client_id):
            return self._client
        best = self._pick(target)
        if best is None:
            raise BleakError("No ShowHome lights in Bluetooth range")
        mesh_id = P.parse_name(best.name)[1]
        if self._client and self._client.is_connected and mesh_id == self._client_id:
            return self._client  # target not heard; keep relaying through the current set
        await self._disconnect()
        device = bluetooth.async_ble_device_from_address(self.hass, best.address, connectable=True)
        if device is None:
            raise BleakError("No connectable Bluetooth path to the lights")
        self._client = await establish_connection(
            BleakClientWithServiceCache, device, best.name, max_attempts=3)
        self._client_id = mesh_id
        _LOG.debug("Connected to %s (%s) via %s", best.name, best.address, best.source)
        try:
            await self._client.start_notify(P.CHAR_FIRST, self._on_notify)
            await self._client.start_notify(P.CHAR_REST, self._on_notify)
        except BleakError as err:
            _LOG.debug("Could not subscribe to replies: %s", err)
        await asyncio.sleep(SETTLE)
        return self._client

    def _on_notify(self, char, data: bytearray) -> None:
        if str(char.uuid) == P.CHAR_FIRST:
            self._rx = bytes(data)
            return
        full, self._rx = getattr(self, "_rx", b"") + bytes(data), b""
        reply = P.decrypt_packet(full)
        _LOG.debug("Reply %s -> %s", full.hex(), f"{reply[0]:04X} {reply[1].hex()}" if reply else "undecodable")

    def _arm_idle(self) -> None:
        if self._idle:
            self._idle.cancel()
        self._idle = self.hass.loop.call_later(
            IDLE_DISCONNECT, lambda: self.hass.async_create_task(self._disconnect()))

    async def _disconnect(self) -> None:
        client, self._client, self._client_id = self._client, None, None
        if client:
            try:
                await client.disconnect()
            except BleakError:
                pass

    async def shutdown(self) -> None:
        if self._idle:
            self._idle.cancel()
        await self._disconnect()

    # ---- high-level actions (dest 0 = every set) ----
    def _targets(self, dest: int) -> list[LightState]:
        if dest == P.BROADCAST:
            return [self.all_state] + [s.state for s in self.sets.values()]
        return [self.sets[dest].state]

    def state_for(self, dest: int) -> LightState:
        return self.all_state if dest == P.BROADCAST else self.sets[dest].state

    async def power(self, dest: int, on: bool) -> None:
        await self.send(dest, self.cmd.power(on))
        for st in self._targets(dest):
            st.on = on
        self.notify()

    async def style(self, dest: int, *, mode: int | None = None, color: int | None = None,
                    bright: int | None = None) -> None:
        cur = self.state_for(dest)
        mode = cur.mode if mode is None else mode
        color = cur.color if color is None else color
        bright = cur.bright if bright is None else bright
        await self.send(dest, self.cmd.power(True), self.cmd.style(mode, color, bright))
        for st in self._targets(dest):
            st.on, st.mode, st.color, st.bright, st.show_slot = True, mode, color, bright, 0
        self.notify()

    async def show(self, dest: int, slot: int, theme: int) -> None:
        await self.send(dest, self.cmd.power(True), self.cmd.show(slot, theme))
        for st in self._targets(dest):
            st.on, st.show_slot = True, slot
            st.show_themes[slot - 1] = theme
        self.notify()
