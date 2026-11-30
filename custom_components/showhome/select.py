"""The Color picker for each set (and for all sets at once).

Like the app, Color means the solid colors/palettes for a mode, and the holiday themes while a
show (Show 1-3, picked as the light's effect) is running; each show remembers its own theme.
"""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import ShowHomeConfigEntry
from . import protocol as P
from . import tree as T
from .const import SIGNAL_NEW_SET, SIGNAL_NEW_TREE
from .entity import ShowHomeEntity, TreeEntity
from .mesh import LightSet, ShowHomeMesh
from .tree_device import TreeDevice

RETIRED = ("_show", "_show_theme", "_timer")  # 0.1 pickers; schedules belong in HA automations


async def async_setup_entry(hass: HomeAssistant, entry: ShowHomeConfigEntry,
                            add: AddEntitiesCallback) -> None:
    reg = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(reg, entry.entry_id):
        if ent.domain == "select" and ent.unique_id.endswith(RETIRED):
            reg.async_remove(ent.entity_id)

    mesh = entry.runtime_data.mesh

    def entities(dest: int) -> list[SelectEntity]:
        return [ColorSelect(mesh, dest)]

    add([e for d in (P.BROADCAST, *mesh.sets) for e in entities(d)])

    @callback
    def new_set(s: LightSet) -> None:
        add(entities(s.mesh_id))

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_SET.format(entry.entry_id), new_set))

    add([PaletteSelect(dev) for dev in entry.runtime_data.trees.values()])
    @callback
    def new_tree(dev: TreeDevice) -> None:
        add([PaletteSelect(dev)])

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_TREE.format(entry.entry_id), new_tree))


class ColorSelect(ShowHomeEntity, SelectEntity, RestoreEntity):
    _attr_name = "Color"
    _attr_icon = "mdi:palette"

    def __init__(self, mesh: ShowHomeMesh, dest: int) -> None:
        super().__init__(mesh, dest, "color")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None:
            return
        if (c := last.attributes.get("mode_color", last.attributes.get("mode_colour"))) in P.COLORS:  # 0.2.0 name
            self.st.color = P.COLORS.index(c)
        themes = last.attributes.get("show_themes")
        if isinstance(themes, list) and len(themes) == 3 and all(t in P.SHOWS for t in themes):
            self.st.show_themes = [P.SHOWS.index(t) for t in themes]

    @property
    def options(self) -> list[str]:
        return P.SHOWS if self.st.show_slot else P.COLORS

    @property
    def current_option(self) -> str:
        st = self.st
        return P.SHOWS[st.show_themes[st.show_slot - 1]] if st.show_slot else P.COLORS[st.color]

    @property
    def extra_state_attributes(self) -> dict:
        # both remembered values, so a restart restores whichever isn't showing
        st = self.st
        return {"mode_color": P.COLORS[st.color], "show_themes": [P.SHOWS[t] for t in st.show_themes]}

    async def async_select_option(self, option: str) -> None:
        st = self.st
        if st.show_slot:
            await self.mesh.show(self.dest, st.show_slot, P.SHOWS.index(option))
        else:
            await self.mesh.style(self.dest, color=P.COLORS.index(option))



CUSTOM = "Custom"


class PaletteSelect(TreeEntity, SelectEntity):
    """The tree's colours for the current effect, as named presets."""

    _attr_name = "Palette"
    _attr_icon = "mdi:palette"

    def __init__(self, dev: TreeDevice) -> None:
        super().__init__(dev, "palette")

    def _match(self) -> str:
        st = self.dev.state
        cols = [tuple(c) for c in st.colors.get(st.mode, [])]
        for name, pal in T.PALETTES.items():
            if cols == pal:
                return name
        return CUSTOM

    @property
    def options(self) -> list[str]:
        return [*T.PALETTES, CUSTOM]

    @property
    def current_option(self) -> str:
        return self._match()

    async def async_select_option(self, option: str) -> None:
        if option in T.PALETTES:
            await self.dev.set_mode(colors=T.PALETTES[option])
