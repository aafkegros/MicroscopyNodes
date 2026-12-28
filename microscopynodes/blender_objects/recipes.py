"""Default channel graphs for GUI imports and convenience loaders.

These functions build or update Blender nodes. No recipe is retained on a handle.
"""
from typing import TYPE_CHECKING

from nodebpy.builder import FloatSocketGrid

from ..blender_state.sources import graph_key, is_managed_import
from ..handle_blender_structs.node_handling import insert_slicing, remove_slicing
from ..nodes.geometry import builders as geometry
from ..nodes.geometry.utilities._import_access import is_bound
from ..nodes.shader.builders import BranchDefaults
from ..nodes.shader.histogram import update_histogram
from .channel_inputs import update_legacy_inputs
from .channels import MeshChannel, VolumeChannel, set_included

if TYPE_CHECKING:
    from .multichannel import MultiChannelObject


DEFAULT_NAMES = ("volume", "surface", "labelmask")


def _feeds_recipe(node, socket):
    """Blender duplicates ID properties. Follow the live input to distinguish copies."""
    key = graph_key(node)
    anchor = node.id_data.nodes.get("SLICE_OUTPUT_" + key)
    if anchor is None and "_MiN_recipe_channel" not in node:
        return True  # Older recipes had only the bundle association.
    target = anchor.inputs[0] if anchor is not None else socket
    seen = set()
    while target is not None and target.is_linked:
        upstream = target.links[0].from_node
        if upstream == node:
            return True
        if upstream in seen:
            break
        seen.add(upstream)
        if upstream.type == "REROUTE":
            target = upstream.inputs[0]
        elif upstream.name in ("SLICE_CUBE_" + key, "GRID_TO_MESH_" + key):
            target = upstream.inputs.get("Grid" if "Grid" in node.outputs else "Mesh")
        else:
            break
    return False


def associated_input(bundle, node):
    """Find the recipe socket in the current tree, including older named inputs."""
    if bundle is None:
        return None
    key = node.get("_MiN_bundle_socket")
    if key is not None:
        socket = next((s for s in bundle.inputs if s.identifier == key), None)
    elif node.name.startswith("IMPORT_ch_id"):
        name = bundle.get("channel_" + graph_key(node))
        if not name:
            return None
        socket = bundle.inputs.get(name)
    else:
        return None
    return socket if socket is not None and _feeds_recipe(node, socket) else None


def import_node(obj, ch):
    """Match only the live recipe in this tree, never a similarly named copy."""
    bundle = obj.node_group.nodes.get("Channel Bundle")
    return next((node for node in obj._import_nodes()
                 if graph_key(node) == ch.identifier and associated_input(bundle, node) is not None), None)


def bundle_input(obj, ch):
    node = import_node(obj, ch)
    return associated_input(obj.node_group.nodes.get("Channel Bundle"), node) if node else None


def reload_layout(dataset):
    """Resolve reusable recipe slots and independent imports from the current graphs."""
    managed = set(dataset_imports(dataset))
    slots: dict[int, set[int]] = {}
    reserved: set[int] = set()
    independent = []
    for node in dataset._imports():
        suffix = graph_key(node).removeprefix("ch_id")
        if suffix.isdigit():
            slot = int(suffix)
            reserved.add(slot)
            if node in managed:
                index = node.get("_MiN_recipe_channel", node.inputs["channel_ix"].default_value)
                slots.setdefault(index, set()).add(slot)
        if node not in managed and is_bound(node):
            independent.append(node)
    return reserved, slots, tuple(independent)


def tree_imports(tree):
    """Only explicit associations with live bundle inputs belong to default recipes."""
    bundle = tree.nodes.get("Channel Bundle")
    return (node for node in tree.nodes if is_managed_import(node) and associated_input(bundle, node) is not None)


def imports(obj: "MultiChannelObject"):
    return tree_imports(obj.node_group)


def dataset_imports(dataset):
    for obj in dataset.objects.values():
        yield from imports(obj)


def frame_color(kind):
    if kind == "volume":
        return (0.506, 0.537, 0.663)
    if kind == "surface":
        return (0.506, 0.663, 0.506)
    if kind == "labelmask":
        return (0.663, 0.506, 0.663)
    return (0.48, 0.55, 0.56)


def configure_material(material, kind):
    if kind == "surface":
        material.blend_method = "HASHED"
    elif kind == "labelmask":
        material.blend_method = "BLEND"


def build_channel(obj, node, socket, kind, name, shader, *, threshold=None, metadata=None):
    """Wire one recipe. Only the dataset loader supplies a slice anchor and prepared metadata."""
    identifier = graph_key(node)
    if kind == "volume":
        info = metadata or {}
        defaults = BranchDefaults(low=info.get("threshold", 0.),
                                  high=info.get("threshold_upper", 1.),
                                  histogram=info.get("histogram") if metadata is not None else [0])
    elif kind == "surface":
        if threshold is None:
            threshold = metadata["threshold"] if metadata else .5
        mesher = geometry.grid_to_mesh(FloatSocketGrid(socket), identifier=identifier, threshold=threshold)
        socket = mesher.o.mesh.socket
        defaults = None
    else:
        defaults = BranchDefaults(label_count=metadata["max"] if metadata else 1)
    entry = obj._add_channel(name, socket, shader, defaults)
    if kind == "surface":
        entry.expose_input("Threshold", mesher.i.threshold, min_value=0., max_value=1.001)
    entry.expose_input("Include", node.inputs["Include"])
    return entry


def add_default_channel(obj: "MultiChannelObject", ch, viz, metadata, geometry_mode):
    """Associate loader-created channels with the dataset reload machinery."""
    kind = obj.local_name
    node = obj._create_import(ch, mesh=kind == "labelmask")
    socket = geometry.slice_anchor(node, ch.identifier, enabled=geometry_mode)
    shader = viz.volume_shader if kind == "volume" else viz.mesh_shader
    entry = build_channel(obj, node, socket, kind, viz.name, shader,
                          threshold=viz.iso_threshold, metadata=metadata)
    node["_MiN_recipe_channel"] = ch.data.ix
    node["_MiN_bundle_socket"] = entry._input.identifier
    return node


def initialize_channel(entry, node, kind, shader, threshold, item):
    """Fill only metadata-dependent defaults still untouched when the edit closes."""
    try:
        if entry._raw_import != node:
            return
    except ReferenceError:
        return  # The script removed this channel before the edit closed.
    if kind == "surface":
        control = entry.inputs.get("Threshold")
        if threshold is None and control is not None and control.value == .5:
            control.value = item.products["grid"].metadata.get("threshold", .5)
        return
    if not entry._branch:
        return
    branch = entry.shader
    if kind == "labelmask":
        count = branch._node("remap_oid").inputs["# Objects"]
        if count.default_value == 1:
            count.default_value = item.products["label_mesh"].metadata["max"]
        return
    info = item.products["grid"].metadata
    if "histogram" in info:
        update_histogram(branch.node_tree, branch._identifier, info["histogram"])
    low = info.get("threshold", 0.)
    if shader.contrast_limits is None and branch.contrast_limits == (0., 1.):
        branch.contrast_limits = (low, min(info.get("threshold_upper", 1.), 1.))
    if shader.alpha_limits is None and branch.alpha_limits == (0., 1.):
        branch.alpha_limits = (low, 1.)


def update_default_channel(obj: "MultiChannelObject", entry, ch, viz):
    """Refresh existing controls without reconstructing the geometry or shader path."""
    if obj.local_name == "surface" and viz.iso_threshold is not None:
        control = entry.inputs.get("Threshold")
        if control is not None:
            control.value = viz.iso_threshold
    if not entry._branch:
        return
    branch = entry.shader
    branch.frame.label = entry.name
    volume = isinstance(entry, VolumeChannel)
    branch._apply_defaults(viz.volume_shader if volume else viz.mesh_shader)
    if volume:
        grid = ch.products.get("grid")
        if grid is not None and "histogram" in grid.metadata:
            update_histogram(branch.node_tree, branch._identifier, grid.metadata["histogram"])
    elif obj.local_name == "labelmask":
        mesh = ch.products.get("label_mesh")
        if mesh is None or "max" not in mesh.metadata:
            return
        try:
            remap = branch._node("remap_oid")
        except KeyError:
            return
        remap.inputs["# Objects"].default_value = mesh.metadata["max"]


def refresh_histogram(volume: "MultiChannelObject", ch, nodes):
    """A deferred RAM result may arrive after the volume channel was detached."""
    if not volume.exists or not any(node.id_data == volume.node_tree for node in nodes):
        return
    for channel in volume.channels.values():
        if isinstance(channel, VolumeChannel) and channel._raw_import in nodes and channel._branch:
            branch = channel.shader
            update_histogram(branch.node_tree, branch._identifier, ch.products["grid"].metadata["histogram"])


def refresh_imports(obj: "MultiChannelObject", model, holder, origin, *, enabled: set[str] | None = None):
    """Refresh recipe bindings, including recipes moved to a renamed tree."""
    sources = {ch.identifier: ch for ch in model.channels}
    for node in imports(obj):
        key = graph_key(node)
        if enabled is None:
            source = sources.get(key)
            if source is not None and geometry.bind_import(node, source, holder.object, origin):
                continue
        elif key in enabled:
            continue
        # Omitted imports must never sample a recycled RAM offset.
        node["_MiN_unloaded"] = True
        set_included(obj, node, False)


def add_channels(obj: "MultiChannelObject", model, channels, slice_cube_mode, holder, origin, slice_cube,
                 *, append, update_settings, initialize):
    """Bind one prepared batch. Only a reload can unload omitted sources."""
    geometry_mode = slice_cube_mode == "GEOMETRY"
    if not append:
        refresh_imports(obj, model, holder, origin, enabled={ch.identifier for ch, _ in channels})

    for ch, viz in channels:
        node = import_node(obj, ch)
        artifact = ch.products["label_mesh" if obj.local_name == "labelmask" else "grid"]
        if artifact.constructors and node is None:
            new_material = not obj.object.data.materials or not obj.object.data.materials[0]
            material = obj._add_material()
            if new_material:
                configure_material(material, obj.local_name)
                material.node_tree.nodes["Add Shaders"].parent.color = frame_color(obj.local_name)
            if initialize:
                obj._gn_frame().color = frame_color(obj.local_name)
            node = add_default_channel(obj, ch, viz, artifact.metadata, geometry_mode)
        if node is None:
            continue
        unloaded = not is_bound(node)
        bound = geometry.bind_import(node, ch, holder.object, origin)
        if bound and unloaded:
            set_included(obj, node, True)
        if update_settings or initialize or append:
            update_channel_settings(obj, ch, viz)
            if initialize or update_settings:
                set_parent_and_slicer(obj, holder.object, slice_cube, ch, geometry_mode)
            else:
                # Appending must preserve existing transforms and shader links.
                configure_geometry_slicing(obj, ch, slice_cube, geometry_mode)
        elif slice_cube is not None:
            slicer = obj.node_group.nodes.get("SLICE_CUBE_" + ch.identifier)
            if slicer and slicer.inputs["Object"].default_value is None:
                slicer.inputs["Object"].default_value = slice_cube
    obj.sort_channel_inputs()
    if not append:
        obj._set_holder(holder.object)
    if channels and update_settings:
        obj.object.rotation_euler = (0.0, 0.0, 0.0)
        obj.object.scale = (1.0, 1.0, 1.0)


def update_settings(obj: "MultiChannelObject", channels):
    channels = [(ch, viz) for ch, viz in channels if bundle_input(obj, ch) is not None]
    if not channels:
        return
    for ch, viz in channels:
        update_channel_settings(obj, ch, viz)
    obj.sort_channel_inputs()
    if any(getattr(viz, obj.local_name) for _, viz in channels):
        obj.object.rotation_euler = (0.0, 0.0, 0.0)
        obj.object.scale = (1.0, 1.0, 1.0)


def update_channel_settings(obj: "MultiChannelObject", ch, viz):
    socket = bundle_input(obj, ch)
    if socket is None:
        return
    node = import_node(obj, ch)
    if not is_bound(node):
        return
    node.label = ch.name
    set_included(obj, node, getattr(viz, obj.local_name))
    entry = obj.channels[socket.name]
    if entry._branch:
        entry.shader.frame["_MiN_bundle_socket"] = socket.identifier
    name = viz.name.replace("-", "_")
    item = next(item for item in socket.node.bundle_items if item.name == socket.name)
    item.name = name
    # Migrate legacy name-based bindings on the first successful rename.
    node["_MiN_source_id"] = ch.identifier
    node["_MiN_recipe_channel"] = ch.data.ix
    node["_MiN_bundle_socket"] = socket.identifier
    update_legacy_inputs(obj.node_group, ch.identifier, name, surface=obj.local_name == "surface")
    update_default_channel(obj, entry, ch, viz)


def slice_cube_target(obj, ch):
    anchor = obj.node_group.nodes.get(f"SLICE_OUTPUT_{ch.identifier}")
    if anchor is not None:
        return anchor.inputs[0]
    mesher = obj.node_group.nodes.get(f"GRID_TO_MESH_{ch.identifier}")
    if mesher is not None:
        return mesher.inputs.get("Grid")
    return bundle_input(obj, ch)


def set_parent_and_slicer(obj, parent, slice_cube, ch, geometry_mode):
    if bundle_input(obj, ch) is None:
        return
    obj.object.parent = parent
    obj.object.matrix_parent_inverse.identity()
    configure_geometry_slicing(obj, ch, slice_cube, geometry_mode)

    for mat in obj.object.data.materials:
        if mat is None or not mat.use_nodes:
            continue
        if geometry_mode:
            remove_slicing(mat.node_tree)
        else:
            insert_slicing(mat.node_tree, slice_cube)


def configure_geometry_slicing(obj, ch, slice_cube, enabled):
    node = import_node(obj, ch)
    geometry.configure_slicing(node, ch.identifier, slice_cube_target(obj, ch), slice_cube, enabled)
