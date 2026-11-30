"""Holiday ShowHome Bluetooth lights (Kupoint controllers, ShowHome app)."""
from __future__ import annotations

from datetime import timedelta

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval

from . import protocol as P
from .const import CONF_SETS, DOMAIN, SIGNAL_NEW_SET
from .mesh import LightSet, ShowHomeMesh

PLATFORMS = [Platform.LIGHT, Platform.SELECT, Platform.SENSOR]
type ShowHomeConfigEntry = ConfigEntry[ShowHomeMesh]


async def async_setup_entry(hass: HomeAssistant, entry: ShowHomeConfigEntry) -> bool:
    mesh = ShowHomeMesh(hass, dict(entry.data.get(CONF_SETS, {})))
    entry.runtime_data = mesh
    devices = dr.async_get(hass)

    def display_name(mesh_id: int) -> str:
        """The set's name as shown in HA (including a rename), for status messages."""
        ident = (DOMAIN, f"{mesh_id:04X}")
        for dev in dr.async_entries_for_config_entry(devices, entry.entry_id):
            if ident in dev.identifiers:
                return dev.name_by_user or dev.name or mesh.sets[mesh_id].name
        return mesh.sets[mesh_id].name

    mesh.display_name = display_name

    @callback
    def new_set(s: LightSet) -> None:
        # Remember the set so its entities exist (as unavailable) while it's unplugged.
        sets = dict(entry.data.get(CONF_SETS, {}))
        sets[f"{s.mesh_id:04X}"] = {"type": s.type_digit, "name": s.name}
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_SETS: sets})
        async_dispatcher_send(hass, SIGNAL_NEW_SET.format(entry.entry_id), s)

    mesh.on_new_set = new_set

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def advert(info: bluetooth.BluetoothServiceInfoBleak, _change: bluetooth.BluetoothChange) -> None:
        mesh.seen(info)

    @callback
    def tick(_now) -> None:  # @callback keeps this on the event loop, not a worker thread
        mesh.refresh_presence()

    entry.async_on_unload(bluetooth.async_register_callback(
        hass, advert,
        bluetooth.BluetoothCallbackMatcher(service_uuid=P.SERVICE_UUID, connectable=True),
        bluetooth.BluetoothScanningMode.ACTIVE))
    entry.async_on_unload(async_track_time_interval(hass, tick, timedelta(seconds=30)))
    mesh.refresh_presence()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ShowHomeConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.shutdown()
    return ok
