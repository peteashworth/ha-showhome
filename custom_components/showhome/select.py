"""Colour, show and sleep-timer pickers for each set (and for all sets at once)."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import ShowHomeConfigEntry
from . import protocol as P
from .const import SIGNAL_NEW_SET
from .entity import ShowHomeEntity
from .mesh import LightState, LightSet, ShowHomeMesh

SHOW_SLOTS = ["None", "Show 1", "Show 2", "Show 3"]


@dataclass(frozen=True)
class Picker:
    key: str
    name: str
    icon: str
    options: list[str]
    get: Callable[[LightState], int]
    put: Callable[[LightState, int], None]  # restore only
    send: Callable[[ShowHomeMesh, int, int], Awaitable[None]]


async def _send_show_theme(mesh: ShowHomeMesh, dest: int, idx: int) -> None:
    st = mesh.state_for(dest)
    if st.show_slot:
        await mesh.show(dest, st.show_slot, idx)
    else:  # just remember it for the next show
        for s in mesh._targets(dest):
            s.show_theme = idx
        mesh.notify()


async def _send_show_slot(mesh: ShowHomeMesh, dest: int, idx: int) -> None:
    if idx:
        await mesh.show(dest, idx, mesh.state_for(dest).show_theme)
    else:  # back to the normal mode/colour
        await mesh.style(dest)


PICKERS = [
    Picker("color", "Colour", "mdi:palette", P.COLORS,
           lambda s: s.color, lambda s, v: setattr(s, "color", v),
           lambda m, d, v: m.style(d, color=v)),
    Picker("show", "Show", "mdi:star-shooting", SHOW_SLOTS,
           lambda s: s.show_slot, lambda s, v: setattr(s, "show_slot", v), _send_show_slot),
    Picker("show_theme", "Show theme", "mdi:party-popper", P.SHOWS,
           lambda s: s.show_theme, lambda s, v: setattr(s, "show_theme", v), _send_show_theme),
    Picker("timer", "Sleep timer", "mdi:timer-outline", P.TIMERS,
           lambda s: s.timer, lambda s, v: setattr(s, "timer", v),
           lambda m, d, v: m.timer(d, v)),
]


async def async_setup_entry(hass: HomeAssistant, entry: ShowHomeConfigEntry,
                            add: AddEntitiesCallback) -> None:
    mesh = entry.runtime_data
    dests = [P.BROADCAST, *mesh.sets]
    add([ShowHomeSelect(mesh, d, p) for d in dests for p in PICKERS])

    @callback
    def new_set(s: LightSet) -> None:
        add([ShowHomeSelect(mesh, s.mesh_id, p) for p in PICKERS])

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_SET.format(entry.entry_id), new_set))


class ShowHomeSelect(ShowHomeEntity, SelectEntity, RestoreEntity):
    def __init__(self, mesh: ShowHomeMesh, dest: int, picker: Picker) -> None:
        super().__init__(mesh, dest, picker.key)
        self.picker = picker
        self._attr_name = picker.name
        self._attr_icon = picker.icon
        self._attr_options = picker.options

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state in self.picker.options:
            self.picker.put(self.st, self.picker.options.index(last.state))

    @property
    def current_option(self) -> str:
        return self.picker.options[self.picker.get(self.st)]

    async def async_select_option(self, option: str) -> None:
        await self.picker.send(self.mesh, self.dest, self.picker.options.index(option))
