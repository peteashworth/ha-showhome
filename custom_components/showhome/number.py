"""Wi-Fi tree sliders: effect speed and the effect's own setting (twinkles, stripe width, ...)."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ShowHomeConfigEntry
from . import tree as T
from .const import SIGNAL_NEW_TREE
from .entity import TreeEntity
from .tree_device import TreeDevice


async def async_setup_entry(hass: HomeAssistant, entry: ShowHomeConfigEntry,
                            add: AddEntitiesCallback) -> None:
    def entities(dev: TreeDevice) -> list[NumberEntity]:
        return [SpeedNumber(dev), DetailNumber(dev)]

    add([e for dev in entry.runtime_data.trees.values() for e in entities(dev)])
    @callback
    def new_tree(dev: TreeDevice) -> None:
        add(entities(dev))

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_TREE.format(entry.entry_id), new_tree))


class SpeedNumber(TreeEntity, NumberEntity):
    """Speed 1-5 (the app's 0-4) for the running effect."""

    _attr_name = "Speed"
    _attr_icon = "mdi:speedometer"
    _attr_native_min_value = 1
    _attr_native_max_value = T.LEVELS
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def __init__(self, dev: TreeDevice) -> None:
        super().__init__(dev, "speed")

    @property
    def available(self) -> bool:
        fx = T.EFFECT_BY_MODE.get(self.dev.state.mode)
        return super().available and (fx is None or fx.speed)

    @property
    def native_value(self) -> int | None:
        st = self.dev.state
        return st.speed[st.mode] + 1 if st.mode in st.speed else None

    async def async_set_native_value(self, value: float) -> None:
        await self.dev.set_mode(speed=int(value) - 1)


class DetailNumber(TreeEntity, NumberEntity):
    """The effect's own slider: twinkles, stripe width/length, wave width or colour depth."""

    _attr_name = "Effect detail"
    _attr_icon = "mdi:tune-variant"
    _attr_native_min_value = 0
    _attr_native_max_value = 10
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def __init__(self, dev: TreeDevice) -> None:
        super().__init__(dev, "detail")

    @property
    def extra_state_attributes(self) -> dict:
        fx = T.EFFECT_BY_MODE.get(self.dev.state.mode)
        return {"controls": fx.option if fx and fx.option else None}

    @property
    def available(self) -> bool:
        fx = T.EFFECT_BY_MODE.get(self.dev.state.mode)
        return super().available and fx is not None and fx.option is not None

    @property
    def native_value(self) -> int | None:
        st = self.dev.state
        return st.option.get(st.mode)

    async def async_set_native_value(self, value: float) -> None:
        await self.dev.set_mode(option=int(value))
