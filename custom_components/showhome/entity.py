"""Base entities: Bluetooth sets/All (ShowHomeEntity) and Wi-Fi trees (TreeEntity).

`dest` is a set's mesh id, or 0 for the "All Holiday Lights" device that drives every set at once.
"""
from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import protocol as P
from .const import DOMAIN
from .mesh import LightState, ShowHomeMesh
from .tree_device import TreeDevice


class ShowHomeEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_assumed_state = True

    def __init__(self, mesh: ShowHomeMesh, dest: int, key: str) -> None:
        self.mesh = mesh
        self.dest = dest
        tag = "all" if dest == P.BROADCAST else f"{dest:04X}"
        self._attr_unique_id = f"showhome_{tag}_{key}"
        if dest == P.BROADCAST:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, "all")}, name="All Holiday Lights",
                manufacturer="Holiday ShowHome", model="Every set at once")
        else:
            s = mesh.sets[dest]
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, tag)}, name=s.name, manufacturer="Holiday ShowHome",
                model=P.TYPE_NAMES.get(s.type_digit, "Light"), serial_number=tag)

    @property
    def st(self) -> LightState:
        return self.mesh.state_for(self.dest)

    @property
    def available(self) -> bool:
        if self.dest == P.BROADCAST:
            return self.mesh.any_present
        return self.mesh.sets[self.dest].present

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.mesh.add_listener(self.async_write_ha_state))


class TreeEntity(CoordinatorEntity[TreeDevice]):
    """Base for a Wi-Fi tree's entities; its state comes from the tree itself (polled)."""

    _attr_has_entity_name = True

    def __init__(self, dev: TreeDevice, key: str) -> None:
        super().__init__(dev)
        self.dev = dev
        self._attr_unique_id = f"showhome_tree_{dev.mac.replace(':', '')}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, dev.mac)}, connections={(CONNECTION_NETWORK_MAC, dev.mac)},
            name=dev.label, manufacturer="Holiday ShowHome", model="Wi-Fi tree / Ultimate String",
            sw_version=dev.client.firmware)
