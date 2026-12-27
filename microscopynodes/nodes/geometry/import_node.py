"""User-editable settings on the instance, evaluated inputs on the shared group."""
from functools import cache
from typing import TypeAlias

import bpy

from ...handle_blender_structs.min_keys import CACHE_OPTIONS
from . import ImportMicroscopyVolume


@cache
def _choice(index, label):
    # Blender requires Python to keep dynamic enum strings alive.
    return str(index), f"{index} · {label}", label, int(index)


def _choices(node, key, selection):
    items = [_choice(index, label) for index, label in node.get(key, {}).items()]
    selected = node.get(selection, 0)
    if selected >= 0 and not any(item[3] == selected for item in items):
        items.append(_choice(str(selected), "Unavailable"))
    return items


def _channels(node, context):
    return _choices(node, "_MiN_channels", "channel")


_DYNAMIC = ("DYNAMIC", "Dynamic", "Choose a level using the view and shared RAM budget", -1)
_REQUIRE_FIXED = ("DYNAMIC", "Select a fixed level", "File caches require a fixed level", -1)


def _scales(node, context):
    items = _choices(node, "_MiN_levels", "resolution")
    if node.cache_option == "IN_RAM":
        items.insert(0, _DYNAMIC)
    elif node.get("resolution") == -1:
        items.insert(0, _REQUIRE_FIXED)
    return items


def _edited(node, context):
    from ...ui.node_menus.volume import queue_ram_edit
    queue_ram_edit(node)


class MicroscopyVolumeNode(bpy.types.GeometryNodeCustomGroup):
    """Edit a source without disturbing its live grid until the import succeeds."""

    bl_idname = "MicroscopyVolumeNode"
    bl_label = ImportMicroscopyVolume._name
    bl_width_default = 300

    file_path: bpy.props.StringProperty(name="File", subtype="FILE_PATH", options=set(), update=_edited)  # type: ignore[valid-type]
    channel: bpy.props.EnumProperty(  # type: ignore[valid-type]
        name="Channel", items=_channels, options=set(), update=_edited,
        get=lambda node: node.get("channel", 0), set=lambda node, value: node.__setitem__("channel", value),
    )
    resolution: bpy.props.EnumProperty(  # type: ignore[valid-type]
        name="Scale", items=_scales, options=set(), update=_edited,
        get=lambda node: node.get("resolution", 0), set=lambda node, value: node.__setitem__("resolution", value),
    )
    cache_option: bpy.props.EnumProperty(name="Location", items=CACHE_OPTIONS, default="IN_RAM", options=set(), update=_edited)  # type: ignore[valid-type]
    cache_path: bpy.props.StringProperty(name="Cache directory", subtype="DIR_PATH", options=set())  # type: ignore[valid-type]
    show_storage: bpy.props.BoolProperty(name="Storage settings", options=set())  # type: ignore[valid-type]
    import_error: bpy.props.StringProperty(options={'SKIP_SAVE'})  # type: ignore[valid-type]

    def init(self, context):
        self.node_tree = ImportMicroscopyVolume.create_group()
        self.inputs["Include"].default_value = True
        self["resolution"] = -1

    @property
    def applied_location(self):
        if self.inputs["Source"].default_value == "In RAM":
            return "IN_RAM"
        policy = self.get("_MiN_location", "PATH")
        return "PATH" if policy == "IN_RAM" else policy

    @property
    def applied_settings(self):
        inputs = self.inputs
        level = -1 if inputs["Scale Mode"].default_value == "Multiscale" else inputs["scale"].default_value
        location = self.applied_location
        path = self.get("_MiN_cache_root", inputs["cache_dir"].default_value) if location == "PATH" else ""
        return (inputs["original_path"].default_value, inputs["channel_ix"].default_value, level, location, path)

    @property
    def requested_settings(self):
        return (self.file_path, self.get("channel", 0), self.get("resolution", 0),
                self.cache_option, self.cache_path if self.cache_option == "PATH" else "")

    def set_choices(self, choices):
        self["_MiN_channels"], self["_MiN_levels"] = choices
        self["_MiN_menu_path"] = self.file_path

    def bound(self, source, batch):
        """Reflect only committed data. No reader or source model is stored on the node."""
        from ...file_to_array.options import source_choices

        data = source.data
        location = source.cache_option or batch.cache_option
        root = source.cache_root if source.cache_option else batch.cache_path
        self["_MiN_location"] = location
        self["_MiN_cache_root"] = root if location == "PATH" else ""
        self["_MiN_axes"] = data.source_axes_order or data.axes_order
        path, channel, level, location, directory = self.applied_settings
        self["channel"], self["resolution"] = channel, level
        self.cache_option, self.cache_path = location, directory
        self.file_path = path
        self.set_choices(data._source_choices or source_choices(data._source_levels or (data,), (data,)))
        self.import_error = ""
        self.inputs["Scale Mode"].hide = True

    def draw_buttons(self, context, layout):
        from ...ui.node_menus.volume import draw_import
        draw_import(self, context, layout)


ImportGroup: TypeAlias = bpy.types.GeometryNodeGroup | MicroscopyVolumeNode
