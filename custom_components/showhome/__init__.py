"""Holiday ShowHome lights: Bluetooth sets (ShowHome app) and Wi-Fi trees (Holiday ShowHome app)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval

from . import protocol as P
from . import star as S
from . import tree as T
from .const import CONF_SETS, CONF_TREES, DOMAIN, SIGNAL_NEW_SET, SIGNAL_NEW_TREE
from .mesh import LightSet, ShowHomeMesh
from .star_link import StarLink
from .tree_api import async_setup_panel
from .tree_device import TreeDevice

_LOG = logging.getLogger(__name__)
TREE_SCAN = timedelta(minutes=10)

PLATFORMS = [Platform.LIGHT, Platform.NUMBER, Platform.SELECT, Platform.SENSOR, Platform.SWITCH]
SERVICE_STAR_SHOW = "star_show"
STAR_SHOW_SCHEMA = vol.Schema({
    vol.Required("show"): vol.In(list(S.STAR_SHOWS)),
    vol.Optional("seconds", default=60): vol.All(vol.Coerce(float), vol.Range(min=0, max=3600)),
})


@dataclass
class ShowHomeData:
    mesh: ShowHomeMesh
    star: StarLink
    trees: dict[str, TreeDevice] = field(default_factory=dict)  # by MAC


type ShowHomeConfigEntry = ConfigEntry[ShowHomeData]


async def async_setup_entry(hass: HomeAssistant, entry: ShowHomeConfigEntry) -> bool:
    mesh = ShowHomeMesh(hass, dict(entry.data.get(CONF_SETS, {})))
    data = entry.runtime_data = ShowHomeData(mesh, StarLink(hass))

    def with_map(dev: TreeDevice) -> TreeDevice:
        """Shows read the tree's bulb map (made in the Holiday Tree panel), if there is one; the star plays along."""
        dev.star = data.star
        def get() -> dict:
            maps = hass.data.get(f"{DOMAIN}_panel")
            return maps.get(dev.mac) if maps else {}
        dev.tree_map = get
        return dev

    for mac, info in entry.data.get(CONF_TREES, {}).items():
        data.trees[mac] = with_map(TreeDevice(hass, mac, info["host"], info["name"]))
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

    async def star_show(call: ServiceCall) -> None:
        """A star show of its own for `seconds` (0 = until the tree changes), then back to following the tree."""
        look = S.STAR_SHOWS[call.data["show"]]
        if call.data["seconds"] == 0:
            data.star.until_tree_changes(look)
        else:
            data.star.start([(look, call.data["seconds"])], f"star {call.data['show']}")

    data.star.attach()
    hass.services.async_register(DOMAIN, SERVICE_STAR_SHOW, star_show, schema=STAR_SHOW_SCHEMA)
    entry.async_on_unload(lambda: hass.services.async_remove(DOMAIN, SERVICE_STAR_SHOW))

    await async_setup_panel(hass)
    for dev in data.trees.values():
        await dev.async_refresh()  # don't block setup on a tree that's unplugged
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def scan_trees(_now=None) -> None:
        """Find Wi-Fi trees the way the app does; add new ones and follow ones whose IP changed."""
        try:
            found = await T.discover()
        except OSError as err:
            _LOG.debug("Tree discovery failed: %s", err)
            return
        trees = dict(entry.data.get(CONF_TREES, {}))
        changed = False
        for mac, host in found.items():
            if mac in data.trees:
                data.trees[mac].host = host
                if trees.get(mac, {}).get("host") != host:
                    trees[mac] = {**trees[mac], "host": host}
                    changed = True
                continue
            name = "Holiday Tree" if not data.trees else f"Holiday Tree {mac[-5:].replace(':', '')}"
            _LOG.info("Found ShowHome Wi-Fi tree %s at %s", mac, host)
            dev = data.trees[mac] = with_map(TreeDevice(hass, mac, host, name))
            trees[mac] = {"host": host, "name": name}
            changed = True
            await dev.async_refresh()
            async_dispatcher_send(hass, SIGNAL_NEW_TREE.format(entry.entry_id), dev)
        if changed:
            hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_TREES: trees})

    entry.async_on_unload(async_track_time_interval(hass, scan_trees, TREE_SCAN))
    entry.async_create_background_task(hass, scan_trees(), "showhome tree discovery")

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
        await entry.runtime_data.mesh.shutdown()
        for dev in entry.runtime_data.trees.values():  # trees first: their shows tell the star when they end
            await dev.shutdown()
        await entry.runtime_data.star.shutdown()
    return ok
