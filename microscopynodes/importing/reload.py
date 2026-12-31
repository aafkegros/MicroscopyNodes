"""Resolve reload targets and default channel associations from live Blender graphs."""
from typing import TYPE_CHECKING

import bpy

from ..blender.modifiers import get_min_gn
from ..nodes.geometry import builders as geometry
from ..nodes.geometry.utilities._import_access import is_bound
from ..objects.channels import set_included
from ..objects.sources import graph_key, is_managed_import

if TYPE_CHECKING:
    from ..objects.multichannel import MultiChannelObject


def poll_holder(self, object):
    try:
        if object is None:
            return False
        if "_MiN_dataset_input_scale" not in object:
            # Empty API holders have no calibrated data yet.
            if "_MiN_cache_option" not in object or "[Microscopy Nodes holder]" not in object.modifiers:
                return False
        scene = self if isinstance(self, bpy.types.Scene) else bpy.context.scene
        if scene.objects.get(object.name) != object:
            return False
        return any(get_min_gn(child) is not None for child in object.children)
    except (ReferenceError, AttributeError, TypeError):
        return False


def valid_reload_object(object, scene=None):
    try:
        scene = scene or bpy.context.scene
        return (
            object is not None
            and bpy.data.objects.get(object.name) == object
            and scene.objects.get(object.name) == object
            and poll_holder(scene, object)
        )
    except (ReferenceError, AttributeError, TypeError):
        return False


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
        if "Mesh Slot" in node.inputs:
            node.inputs["Mesh Slot"].default_value = 0
        node["_MiN_unloaded"] = True
        set_included(obj, node, False)
