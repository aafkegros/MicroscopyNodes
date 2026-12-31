"""User-editable settings on the instance, evaluated inputs on the shared group."""
from functools import cache
from typing import TypeAlias

import bpy

from ...blender.constants import CACHE_OPTIONS, LABEL_MESHERS
from . import ImportMicroscopyVolume, ImportMicroscopyMeshes
from .utilities._import_access import ImportSettings, applied_settings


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


_DYNAMIC = ("DYNAMIC", "Dynamic", "Choose a level using the view and streaming data budget", -1)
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


class _ImportNode:
    """Shared controls for a single live import."""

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
        self.node_tree = self.group.create_group()
        self.inputs["Include"].default_value = True
        self["resolution"] = -1

    @property
    def applied_settings(self) -> ImportSettings:
        return applied_settings(self)

    @property
    def requested_settings(self) -> ImportSettings:
        level = self.get("resolution", 0)
        return ImportSettings(self.file_path, self.get("channel", 0), "dynamic" if level == -1 else level,
                              self.cache_option, (self.cache_path or None) if self.cache_option == "PATH" else None)

    def set_choices(self, choices):
        self["_MiN_channels"], self["_MiN_levels"] = choices
        self["_MiN_menu_path"] = self.file_path

    def bound(self, source):
        """Reflect only committed data. No reader or source model is stored on the node."""
        from ...io.metadata import source_choices

        data = source.data
        self["_MiN_location"] = source.cache_option
        self["_MiN_cache_root"] = source.cache_root
        self["_MiN_axes"] = data.source_axes_order or data.axes_order
        settings = self.applied_settings
        self["channel"] = settings.channel
        self["resolution"] = -1 if settings.resolution == "dynamic" else settings.resolution
        self.cache_option = settings.cache_option
        self.cache_path = settings.cache_path or ""
        self.file_path = settings.path
        self.set_choices(data._source_choices or source_choices(data._source_levels or (data,), (data,)))
        self.import_error = ""
        self.inputs["Scale Mode"].hide = True

    def draw_buttons(self, context, layout):
        from ...ui.node_menus.volume import draw_import
        draw_import(self, context, layout)


class MicroscopyVolumeNode(_ImportNode, bpy.types.GeometryNodeCustomGroup):
    bl_idname = "MicroscopyVolumeNode"
    group = ImportMicroscopyVolume
    bl_label = group._name


def _preset(node, context):
    from ...io.mesher import LabelMesher
    mesh = LabelMesher("openvdb", node.mesh_resolution)
    node.adaptivity, node.reduction_factor, node.max_error = mesh.adaptivity, mesh.reduction_factor, mesh.max_error
    _edited(node, context)


class MicroscopyLabelmaskNode(_ImportNode, bpy.types.GeometryNodeCustomGroup):
    bl_idname = "MicroscopyLabelmaskNode"
    group = ImportMicroscopyMeshes
    bl_label = group._name

    mesher: bpy.props.EnumProperty(  # type: ignore[valid-type]
        name="Labelmasking", options=set(), update=_edited,
        items=LABEL_MESHERS,
    )
    mesh_resolution: bpy.props.IntProperty(min=0, options={'HIDDEN'}, update=_preset)  # type: ignore[valid-type]
    adaptivity: bpy.props.FloatProperty(name="Adaptivity", min=0, max=1, options=set(), update=_edited)  # type: ignore[valid-type]
    reduction_factor: bpy.props.IntProperty(name="Reduction Factor", min=0, options=set(), update=_edited)  # type: ignore[valid-type]
    max_error: bpy.props.FloatProperty(name="Max Error", min=0, options=set(), update=_edited,  # type: ignore[valid-type]
                                       description="Maximum error in sampled voxels")

    @property
    def requested_settings(self) -> ImportSettings:
        from ...importing.preparation import default_mesher
        from ...io.mesher import LabelMesher
        backend = None if self.mesher == "auto" else self.mesher
        mesh = LabelMesher(backend or default_mesher(self.cache_option), self.mesh_resolution,
                           **{key: getattr(self, key) for key in ("adaptivity", "reduction_factor", "max_error")
                              if self.is_property_set(key)})
        return super().requested_settings._replace(
            mesher=backend, mesh_resolution=self.mesh_resolution, **mesh.parameters,
        )

    def bound(self, source):
        self["_MiN_auto_mesher"] = source.auto_mesher
        self["_MiN_mesh_parameters"] = source.label_mesher().parameters
        super().bound(source)
        self.mesher = self.applied_settings.mesher or "auto"
        if self.mesh_resolution != source.mesh_resolution:
            self.mesh_resolution = source.mesh_resolution
        for key, value in self.applied_settings.mesh_parameters.items():
            setattr(self, key, value)


CustomImport: TypeAlias = MicroscopyVolumeNode | MicroscopyLabelmaskNode
ImportGroup: TypeAlias = bpy.types.GeometryNodeGroup | CustomImport
