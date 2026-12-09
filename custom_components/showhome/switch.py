"""Star follows tree: on, the tree-top star matches whatever the tree is doing; off, it's left alone."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import ShowHomeConfigEntry
from .star_link import StarLink


async def async_setup_entry(hass: HomeAssistant, entry: ShowHomeConfigEntry,
                            add: AddEntitiesCallback) -> None:
    add([StarFollowSwitch(entry.runtime_data.star, entry.entry_id)])


class StarFollowSwitch(SwitchEntity, RestoreEntity):
    _attr_name = "Star follows tree"
    _attr_icon = "mdi:star-shooting"
    _attr_should_poll = False

    def __init__(self, star: StarLink, entry_id: str) -> None:
        self.star = star
        self._attr_unique_id = f"{entry_id}_star_follows_tree"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            self.star.set_following(last.state != "off")

    @property
    def is_on(self) -> bool:
        return self.star.following

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.star.set_following(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.star.set_following(False)
        self.async_write_ha_state()
