"""A Status sensor per set (and for All): what the last command did — Sending…, ✓ Got it, ⚠ No reply."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ShowHomeConfigEntry
from . import protocol as P
from .const import SIGNAL_NEW_SET
from .entity import ShowHomeEntity
from .mesh import READY, LightSet, ShowHomeMesh


async def async_setup_entry(hass: HomeAssistant, entry: ShowHomeConfigEntry,
                            add: AddEntitiesCallback) -> None:
    mesh = entry.runtime_data.mesh
    add([StatusSensor(mesh, d) for d in (P.BROADCAST, *mesh.sets)])

    @callback
    def new_set(s: LightSet) -> None:
        add([StatusSensor(mesh, s.mesh_id)])

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_SET.format(entry.entry_id), new_set))


class StatusSensor(ShowHomeEntity, SensorEntity):
    _attr_name = "Status"
    _attr_icon = "mdi:bluetooth-transfer"
    _attr_assumed_state = False

    def __init__(self, mesh: ShowHomeMesh, dest: int) -> None:
        super().__init__(mesh, dest, "status")

    @property
    def native_value(self) -> str:
        return self.mesh.status.get(self.dest, READY)
