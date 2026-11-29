"""The light mesh: tracks which ShowHome sets are plugged in and sends commands to them.

Every set relays for the others, so a connection to any one reaches all of them.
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
REPEATS = 2  # the lights never acknowledge, so send each command twice


@dataclass
class LightState:
    """What we last told a set (the lights can't report their own state)."""

    on: bool = True
    mode: int = 0
    color: int = 20  # Christmas
    bright: int = 4  # level 5
    show_slot: int = 0  # 0 = no show
    show_theme: int = 0
    timer: int = 0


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
        was = s.present
        s.address, s.last_seen = info.address, time.monotonic()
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
    async def send(self, dest: int, data: bytes) -> None:
        async with self._lock:
            for attempt in range(2):
                try:
                    client = await self._connect()
                    for _ in range(REPEATS):
                        pkt = P.mesh_packet(dest, data)
                        await client.write_gatt_char(P.CHAR_FIRST, pkt[:20], response=True)
                        await client.write_gatt_char(P.CHAR_REST, pkt[20:], response=True)
                        await asyncio.sleep(0.15)
                    break
                except (BleakError, TimeoutError, asyncio.TimeoutError) as err:
                    _LOG.debug("Send failed (attempt %s): %s", attempt + 1, err)
                    await self._disconnect()
                    if attempt:
                        raise
            self._arm_idle()

    async def _connect(self) -> BleakClientWithServiceCache:
        if self._client and self._client.is_connected:
            return self._client
        # Use the strongest set we can currently hear; it relays to the rest.
        best = None
        for info in bluetooth.async_discovered_service_info(self.hass, connectable=True):
            if P.parse_name(info.name) and (best is None or info.rssi > best.rssi):
                best = info
        if best is None:
            raise BleakError("No ShowHome lights in Bluetooth range")
        device = bluetooth.async_ble_device_from_address(self.hass, best.address, connectable=True)
        if device is None:
            raise BleakError("No connectable Bluetooth path to the lights")
        self._client = await establish_connection(
            BleakClientWithServiceCache, device, best.name, max_attempts=3)
        return self._client

    def _arm_idle(self) -> None:
        if self._idle:
            self._idle.cancel()
        self._idle = self.hass.loop.call_later(
            IDLE_DISCONNECT, lambda: self.hass.async_create_task(self._disconnect()))

    async def _disconnect(self) -> None:
        client, self._client = self._client, None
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
        await self.send(dest, self.cmd.style(mode, color, bright))
        for st in self._targets(dest):
            st.on, st.mode, st.color, st.bright, st.show_slot = True, mode, color, bright, 0
        self.notify()

    async def show(self, dest: int, slot: int, theme: int) -> None:
        await self.send(dest, self.cmd.show(slot, theme))
        for st in self._targets(dest):
            st.on, st.show_slot, st.show_theme = True, slot, theme
        self.notify()

    async def timer(self, dest: int, idx: int) -> None:
        await self.send(dest, self.cmd.timer(idx))
        for st in self._targets(dest):
            st.timer = idx
        self.notify()
