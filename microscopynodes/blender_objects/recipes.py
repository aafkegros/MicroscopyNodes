"""Default channel graphs for GUI imports and convenience loaders.

These functions build or update Blender nodes. No recipe is retained on a handle.
"""
from dataclasses import dataclass
from typing import TYPE_CHECKING

import bpy
from nodebpy.builder import FloatSocketGrid, GeometrySocket
from numpy.typing import ArrayLike

from ..handle_blender_structs.min_keys import min_keys
from ..handle_blender_structs.node_handling import get_socket, set_name_socket
from ..nodes.geometry import builders as geometry
from ..nodes.shader.histogram import update_histogram
from ..ui.preferences import addon_preferences
from .channels import set_included

if TYPE_CHECKING:
    from .multichannel import MultiChannelObject
    from .channels import MeshChannel, VolumeChannel


@dataclass(frozen=True)
class _BranchDefaults:
    """One-time shader inputs from the prepared data and the requested layout."""
    identifier: str
    slot: int
    low: float = 0.
    high: float = 1.
    histogram: ArrayLike | None = None
    label_count: int | None = None


def frame_color(kind):
    if kind == min_keys.VOLUME:
        return (0.506, 0.537, 0.663)
    if kind == min_keys.SURFACE:
        return (0.506, 0.663, 0.506)
    if kind == min_keys.LABELMASK:
        return (0.663, 0.506, 0.663)
    return (0.48, 0.55, 0.56)


def configure_material(material, kind):
    if kind == min_keys.SURFACE:
        material.blend_method = "HASHED"
    elif kind == min_keys.LABELMASK:
        material.blend_method = "BLEND"


def add_default_channel(obj: "MultiChannelObject", ch, viz, metadata, geometry_mode):
    """Build the default path only when an import is first added to this tree."""
    labels = obj.min_type == min_keys.LABELMASK
    node = obj.create_import(ch, mesh=labels)
    socket = geometry.slice_anchor(node, ch.identifier, enabled=geometry_mode)
    entry: MeshChannel | VolumeChannel
    if labels:
        defaults = _BranchDefaults(ch.identifier, ch.slot, label_count=metadata["max"])
        entry = obj.add_channel(viz.name, mesh=GeometrySocket(socket), shader=viz.mesh_shader, _defaults=defaults)
    elif obj.min_type == min_keys.SURFACE:
        mesher = geometry.grid_to_mesh(FloatSocketGrid(socket), identifier=ch.identifier,
                                       threshold=metadata["threshold"])
        entry = obj.add_channel(viz.name, mesh=mesher.o.mesh, shader=viz.mesh_shader,
                                _defaults=_BranchDefaults(ch.identifier, ch.slot))
        entry.expose_input("Threshold", mesher.i.threshold, min_value=0., max_value=1.001)
    else:
        defaults = _BranchDefaults(ch.identifier, ch.slot, low=metadata.get("threshold", 0.),
                                   high=metadata.get("threshold_upper", 1.), histogram=metadata.get("histogram"))
        entry = obj.add_channel(viz.name, grid=FloatSocketGrid(socket), shader=viz.volume_shader, _defaults=defaults)
    node["_MiN_bundle_socket"] = entry._input.identifier


def update_default_channel(obj: "MultiChannelObject", entry, ch, viz):
    """Refresh existing controls without reconstructing the geometry or shader path."""
    if obj.min_type == min_keys.SURFACE:
        # Older surface trees exposed four obsolete voxel size inputs.
        for i in range(4):
            socket = get_socket(obj.node_group, ch, min_type="VOXEL_SIZE", internal_append=str(i))
            if socket is not None:
                obj.node_group.interface.remove(item=socket)
    if not entry._branch:
        return
    branch = entry.shader
    branch.frame.label = entry.name
    branch.apply_defaults(viz.volume_shader if obj.is_volume else viz.mesh_shader)
    if obj.is_volume:
        grid = ch.products.get("grid")
        if grid is not None and "histogram" in grid.metadata:
            update_histogram(branch.node_tree, ch.identifier, grid.metadata["histogram"])
    elif obj.min_type == min_keys.LABELMASK:
        mesh = ch.products.get("label_mesh")
        if mesh is None or "max" not in mesh.metadata:
            return
        try:
            remap = branch._node("remap_oid")
        except KeyError:
            return
        remap.inputs["# Objects"].default_value = mesh.metadata["max"]


def _required_slots(model):
    buffer = int(getattr(addon_preferences(bpy.context), "extra_channel_slots", 2))
    return max(ch.slot for ch in model.channels) + 1 + buffer


def refresh_imports(obj: "MultiChannelObject", model, holder, *, enabled: set[str]):
    """Rebind scripted imports to prepared data without applying default recipes."""
    origin = -holder.dataset_intermediate_bbox[0]
    sources = {ch.identifier: ch for ch in model.channels}
    for node in obj.import_nodes:
        key = node.get("_MiN_source_id", node.name.removeprefix("IMPORT_"))
        # A script can use a grid in any tree, independently of the default recipe.
        if _scripted_import(node):
            source = sources.get(key)
            grid = source.products.get("grid") if source is not None else None
            if grid is not None and grid.constructors:
                obj.update_ch_data(source, grid, origin, preserve_include=True)
                continue
        elif key in enabled:
            continue
        # Omitted imports must never sample a recycled RAM offset.
        node["_MiN_unloaded"] = True
        set_included(obj, node, False)


def add_channels(obj: "MultiChannelObject", model, channels, slice_cube_mode, holder, slice_cube,
                 *, append, update_settings, initialize):
    """Bind one prepared batch. Only a reload can unload omitted sources."""
    geometry_mode = slice_cube_mode == "GEOMETRY"
    count = _required_slots(model)
    obj.ensure_channel_capacity(count)
    origin = -holder.dataset_intermediate_bbox[0]
    if not append:
        refresh_imports(obj, model, holder, enabled={ch.identifier for ch, _ in channels})

    for ch, viz in channels:
        node = obj.import_node(ch)
        if node is not None and _scripted_import(node):
            continue
        artifact = ch.products["label_mesh" if obj.min_type == min_keys.LABELMASK else "grid"]
        if artifact.constructors and node is None:
            obj.add_material(count=count)
            add_default_channel(obj, ch, viz, artifact.metadata, geometry_mode)
        obj.update_ch_data(ch, artifact, origin)
        node = obj.import_node(ch)
        if node is None:
            continue
        node.inputs["Holder"].default_value = holder.object
        if update_settings or initialize or append:
            update_channel_settings(obj, ch, viz)
            if initialize or update_settings:
                obj.set_parent_and_slicer(holder.object, slice_cube, ch, geometry_mode)
            else:
                # Appending must preserve existing transforms and shader links.
                obj.configure_geometry_slicing(ch, slice_cube, geometry_mode)
        elif slice_cube is not None:
            slicer = obj.node_group.nodes.get("SLICE_CUBE_" + ch.identifier)
            if slicer and slicer.inputs["Object"].default_value is None:
                slicer.inputs["Object"].default_value = slice_cube
    obj.sort_channel_inputs()
    if not append:
        obj.set_holder(holder.object)
    if channels and update_settings:
        obj.object.rotation_euler = (0.0, 0.0, 0.0)
        obj.object.scale = (1.0, 1.0, 1.0)


def _scripted_import(node):
    return "_MiN_source_id" in node and "_MiN_bundle_socket" not in node


def update_settings(obj: "MultiChannelObject", dataset_model, channels):
    obj.ensure_channel_capacity(_required_slots(dataset_model))
    for ch, viz in channels:
        update_channel_settings(obj, ch, viz)
    obj.sort_channel_inputs()
    if any(getattr(viz, obj.min_type.name.lower()) for _, viz in channels):
        obj.object.rotation_euler = (0.0, 0.0, 0.0)
        obj.object.scale = (1.0, 1.0, 1.0)


def update_channel_settings(obj: "MultiChannelObject", ch, viz):
    node = obj.import_node(ch)
    if node is None or node.get("_MiN_unloaded") or _scripted_import(node):
        return
    node.label = ch.name
    set_included(obj, node, getattr(viz, obj.min_type.name.lower()))
    socket = obj.channel_bundle_input(ch)
    if socket is None:
        return
    entry = obj.bundle[socket.name]
    if entry._branch:
        entry.shader.frame["_MiN_bundle_socket"] = socket.identifier
    obj.update_channel_bundle_name(ch, viz.name)
    for socket in obj.node_group.interface.items_tree:
        if (isinstance(socket, bpy.types.NodeTreeInterfaceSocket)
                and f"[{ch.identifier}_" in socket.default_attribute_name):
            set_name_socket(socket, viz.name.replace("-", "_"))

    update_default_channel(obj, entry, ch, viz)
