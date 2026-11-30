"""The light mesh: tracks which ShowHome sets are plugged in and sends commands to them.

Sets can relay for each other, but not reliably, so commands go straight to the target set over
its own connection (kept open for a while so the next tap is quick). After each command the set
is asked to report in; its reply is the only confirmation these lights can give.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from . import protocol as P

_LOG = logging.getLogger(__name__)
IDLE_DISCONNECT = 60  # seconds; frees the proxy slot so the phone app can still connect
MAX_LINKS = 3  # open connections at once (a proxy has only a few slots)
SEEN_TIMEOUT = 300  # a set not heard from for this long is shown as unavailable
REPEATS = 2  # each command is written twice before asking the set to confirm
REPEAT_GAP = 0.15
# A set busy applying a change often ignores the first query, then answers a repeat at once,
# so ask again quickly rather than waiting long for one answer.
QUERY_WAITS = (0.6, 0.9, 1.5)
ATTEMPTS = 3
CONN_ERRORS = (BleakError, TimeoutError, asyncio.TimeoutError)
READY = "Ready"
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


class SendFailed(HomeAssistantError):
    """No set confirmed the command."""


class _Link:
    """An open connection to one set."""

    def __init__(self, mesh_id: int, client: BleakClientWithServiceCache) -> None:
        self.mesh_id = mesh_id
        self.client = client
        self.lock = asyncio.Lock()  # a packet's two writes must not interleave with another's
        self.rx = b""
        self.idle: asyncio.TimerHandle | None = None
        self.used = time.monotonic()


class ShowHomeMesh:
    def __init__(self, hass: HomeAssistant, known: dict[str, dict]) -> None:
        self.hass = hass
        self.sets: dict[int, LightSet] = {}
        for key, info in known.items():
            mesh_id = int(key, 16)
            self.sets[mesh_id] = LightSet(mesh_id, info["type"], info["name"])
        self.all_state = LightState()
        self.cmd = P.Commands()
        self._links: dict[int, _Link] = {}
        self._connecting: dict[int, asyncio.Lock] = {}
        self.status: dict[int, str] = {}  # dest -> what the last command did, for the Status sensor
        self._waiters: dict[int, asyncio.Future[None]] = {}  # mesh id -> waiting for its reply
        self.display_name: Callable[[int], str] = lambda mesh_id: self.sets[mesh_id].name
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
        """Send to one set, or to every set for dest 0, and record what happened in `status`.

        Raises SendFailed if no set confirmed it.
        """
        if dest != P.BROADCAST:
            self._set_status([dest], "Sending…")
            ok = await self._deliver(dest, datas)
            self._set_status([dest], "✓ Got it" if ok else "⚠ No reply, try again")
            if not ok:
                raise SendFailed(f"{self.display_name(dest)} didn't respond")
            return

        ids = [s.mesh_id for s in self.sets.values() if s.present] or list(self.sets)
        self._set_status([P.BROADCAST, *ids], "Sending…")
        direct = None  # the set the broadcast was written to; the others only heard it relayed
        try:  # one broadcast first so the sets change together
            link = await self._link(None)
            async with link.lock:
                await self._write(link, P.BROADCAST, datas)
            direct = link.mesh_id
        except CONN_ERRORS as err:
            _LOG.debug("Broadcast failed: %s", err)
        # then each set gets its own copy and confirms (a relayed broadcast may never arrive,
        # and a set answers the query either way, so only the direct set skips the copy)
        results = await asyncio.gather(*(self._deliver(i, datas, resend_first=i != direct) for i in ids))
        for i, ok in zip(ids, results):
            self._set_status([i], "✓ Got it" if ok else "⚠ No reply, try again")
        missed = [self.display_name(i) for i, ok in zip(ids, results) if not ok]
        if not missed:
            self._set_status([P.BROADCAST], f"✓ All {len(ids)} sets got it" if len(ids) > 1 else "✓ Got it")
        elif len(missed) < len(ids):
            self._set_status([P.BROADCAST], f"⚠ No reply from {', '.join(missed)}")
        else:
            self._set_status([P.BROADCAST], "⚠ No reply, try again")
            raise SendFailed("No holiday lights responded")

    def _set_status(self, dests: list[int], text: str) -> None:
        for d in dests:
            self.status[d] = text
        self.notify()

    async def _deliver(self, mesh_id: int, datas: tuple[bytes, ...], resend_first: bool = True) -> bool:
        """Get `datas` to one set and have it confirm; True once it answers."""
        for attempt in range(ATTEMPTS):
            link = None
            try:
                link = await self._link(mesh_id)
                async with link.lock:
                    if resend_first or attempt:
                        await self._write(link, mesh_id, datas)
                    if await self._confirm(link, mesh_id):
                        return True
                    resend_first = True
                    _LOG.debug("No reply from %04X (attempt %s)", mesh_id, attempt + 1)
            except CONN_ERRORS as err:
                _LOG.debug("Sending to %04X failed (attempt %s): %s", mesh_id, attempt + 1, err)
                if link:
                    await self._drop(link)
        return False

    async def _write(self, link: _Link, dest: int, datas: tuple[bytes, ...]) -> None:
        for data in datas:
            for _ in range(REPEATS):
                pkt = P.mesh_packet(dest, data)  # fresh sequence number each time
                # Unconfirmed writes: the two halves must arrive back to back
                await link.client.write_gatt_char(P.CHAR_FIRST, pkt[:20], response=False)
                await link.client.write_gatt_char(P.CHAR_REST, pkt[20:], response=False)
                _LOG.debug("Sent to %04X via %04X: %s", dest, link.mesh_id, data.hex())
                await asyncio.sleep(REPEAT_GAP)
        self._touch(link)

    async def _confirm(self, link: _Link, mesh_id: int) -> bool:
        """Ask the set to report in (re-asking a few times) and wait for its answer."""
        fut: asyncio.Future[None] = self.hass.loop.create_future()
        self._waiters[mesh_id] = fut  # replaces any earlier wait: a late old reply mustn't count
        try:
            for wait in QUERY_WAITS:
                pkt = P.mesh_packet(mesh_id, self.cmd.query())
                await link.client.write_gatt_char(P.CHAR_FIRST, pkt[:20], response=False)
                await link.client.write_gatt_char(P.CHAR_REST, pkt[20:], response=False)
                try:
                    await asyncio.wait_for(asyncio.shield(fut), wait)
                    return True
                except (TimeoutError, asyncio.TimeoutError):
                    continue
            return False
        finally:
            if self._waiters.get(mesh_id) is fut:
                del self._waiters[mesh_id]

    def _pick(self, target: int | None):
        """The advert to connect to: the target set if we can hear it, else the strongest set.

        A set takes a new random address every power-up and HA keeps the old one cached for a
        while, so only the most recent advert per set counts.
        """
        now = time.monotonic()
        latest: dict[int, bluetooth.BluetoothServiceInfoBleak] = {}
        for info in bluetooth.async_discovered_service_info(self.hass, connectable=True):
            parsed = P.parse_name(info.name)
            if not parsed or now - info.time > SEEN_TIMEOUT:  # same rule as `present`
                continue
            prev = latest.get(parsed[1])
            if prev is None or info.time > prev.time:
                latest[parsed[1]] = info
        if target is not None and target in latest:
            return latest[target]
        if target is None:  # any set will do: prefer one we're already connected to
            for mesh_id, info in latest.items():
                if (link := self._links.get(mesh_id)) and link.client.is_connected:
                    return info
        return max(latest.values(), key=lambda i: i.rssi, default=None)

    async def _link(self, target: int | None) -> _Link:
        """An open connection to `target` (or, if it can't be heard, to the strongest set)."""
        best = self._pick(target)
        if best is None:
            raise BleakError("No ShowHome lights in Bluetooth range")
        mesh_id = P.parse_name(best.name)[1]
        async with self._connecting.setdefault(mesh_id, asyncio.Lock()):
            link = self._links.get(mesh_id)
            if link and link.client.is_connected:
                return link
            if link:
                await self._drop(link)
            if len(self._links) >= MAX_LINKS:  # make room: close the least recently used
                await self._drop(min(self._links.values(), key=lambda lk: lk.used))
            device = bluetooth.async_ble_device_from_address(self.hass, best.address, connectable=True)
            if device is None:
                raise BleakError("No connectable Bluetooth path to the lights")
            client = await establish_connection(
                BleakClientWithServiceCache, device, best.name, max_attempts=3)
            link = self._links[mesh_id] = _Link(mesh_id, client)
            _LOG.debug("Connected to %s (%s) via %s", best.name, best.address, best.source)
            try:
                await client.start_notify(P.CHAR_FIRST, lambda c, d: self._on_notify(link, c, d))
                await client.start_notify(P.CHAR_REST, lambda c, d: self._on_notify(link, c, d))
            except BleakError as err:
                _LOG.debug("Could not subscribe to replies: %s", err)
            await asyncio.sleep(SETTLE)
            self._touch(link)
            return link

    def _on_notify(self, link: _Link, char, data: bytearray) -> None:
        if str(char.uuid) == P.CHAR_FIRST:
            link.rx = bytes(data)
            return
        full, link.rx = link.rx + bytes(data), b""
        reply = P.decrypt_packet(full)
        _LOG.debug("Reply via %04X: %s", link.mesh_id, f"{reply[0]:04X} {reply[1].hex()}" if reply else "undecodable")
        # a set's reply can come back through any connection, not just its own
        if reply and (fut := self._waiters.get(reply[0])) and not fut.done():
            fut.set_result(None)

    def _touch(self, link: _Link) -> None:
        link.used = time.monotonic()
        if link.idle:
            link.idle.cancel()
        link.idle = self.hass.loop.call_later(
            IDLE_DISCONNECT, lambda: self.hass.async_create_task(self._drop(link)))

    async def _drop(self, link: _Link) -> None:
        if link.idle:
            link.idle.cancel()
        if self._links.get(link.mesh_id) is link:
            del self._links[link.mesh_id]
        try:
            await link.client.disconnect()
        except BleakError:
            pass

    async def shutdown(self) -> None:
        for link in list(self._links.values()):
            await self._drop(link)

    # ---- high-level actions (dest 0 = every set) ----
    def _targets(self, dest: int) -> list[LightState]:
        if dest == P.BROADCAST:
            return [self.all_state] + [s.state for s in self.sets.values()]
        return [self.sets[dest].state]

    def state_for(self, dest: int) -> LightState:
        return self.all_state if dest == P.BROADCAST else self.sets[dest].state

    async def _apply(self, dest: int, change: Callable[[LightState], None], *datas: bytes) -> None:
        """Show the change straight away, then send it; undo the display if nothing confirmed it."""
        before = [(st, copy.deepcopy(st)) for st in self._targets(dest)]
        for st, _ in before:
            change(st)
        self.notify()
        try:
            await self.send(dest, *datas)
        except SendFailed:
            for st, old in before:
                st.__dict__.update(old.__dict__)
            self.notify()
            raise

    async def power(self, dest: int, on: bool) -> None:
        def change(st: LightState) -> None:
            st.on = on
        await self._apply(dest, change, self.cmd.power(on))

    async def style(self, dest: int, *, mode: int | None = None, color: int | None = None,
                    bright: int | None = None) -> None:
        cur = self.state_for(dest)
        mode = cur.mode if mode is None else mode
        color = cur.color if color is None else color
        bright = cur.bright if bright is None else bright

        def change(st: LightState) -> None:
            st.on, st.mode, st.color, st.bright, st.show_slot = True, mode, color, bright, 0
        await self._apply(dest, change, self.cmd.power(True), self.cmd.style(mode, color, bright))

    async def show(self, dest: int, slot: int, theme: int) -> None:
        def change(st: LightState) -> None:
            st.on, st.show_slot = True, slot
            st.show_themes[slot - 1] = theme
        await self._apply(dest, change, self.cmd.power(True), self.cmd.show(slot, theme))
