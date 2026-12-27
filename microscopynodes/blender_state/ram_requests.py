"""Read one refresh's grid consumers from Blender on the main thread."""
from dataclasses import dataclass

import bpy
import numpy as np
from mathutils import Matrix

from ..blender_objects.channels import inclusion_control
from ..handle_blender_structs.node_handling import get_min_gn
from ..io.multiscale import Frustum
from ..nodes.geometry import affine as calibration
from .sources import is_stream_input, source_id


@dataclass(frozen=True, eq=False)
class GridRequest:
    """One enabled import, or a recipe awaiting its Blender node. Never sent to a worker."""
    node: bpy.types.Node | None
    recipe: str | None
    frame: int
    mode: str
    affine: np.ndarray | None
    view: Frustum | None
    visible: bool
    instance: int | str | None

    @property
    def demand(self):
        clip = self.view.clip.tobytes() if self.view is not None else None
        return self.frame, self.mode, clip


def _required_trees(holder, deps, render):
    trees = {}
    required = set()
    for obj in holder.children:
        mod = get_min_gn(obj)
        if mod is None or mod.node_group is None:
            continue
        trees[obj] = mod
        evaluated = obj.evaluated_get(deps)
        hidden = evaluated.hide_render if render else evaluated.hide_viewport or obj.hide_get()
        if not hidden:
            required.add(obj)

    # Object Info can read a hidden volume, including through another hidden mesh.
    pending = list(required)
    while pending:
        for node in trees[pending.pop()].node_group.nodes:
            if node.bl_idname == "GeometryNodeObjectInfo":
                other = node.inputs["Object"].default_value
                if other in trees and other not in required:
                    required.add(other)
                    pending.append(other)
    for obj, mod in trees.items():
        yield obj, mod, obj in required


def _channel(node, sources, pending, bound):
    if node in pending:
        return sources[pending[node]]
    if node.get("_MiN_unloaded") or node.inputs["Source"].default_value != "In RAM":
        return None
    # Use the actual instance on ordinary refreshes. Graph IDs resolve a
    # recipe on attachment, a new duplicate, or a fresh tree after undo.
    channel = bound.get(node.as_pointer())
    if channel is None:
        channel = sources.get(source_id(node))
    if channel is None and "_MiN_source_id" not in node:
        # Only adopt manually added groups when the file and index are unambiguous.
        path, index = node.inputs.get("original_path"), node.inputs.get("channel_ix")
        if path and index:
            matches = [c for c in sources.values() if c.channel.data.source == path.default_value
                       and c.channel.data.ix == index.default_value]
            if len(matches) == 1:
                return matches[0]
    return channel


def _instances(holder, deps, render, sources, pending, incoming, bound, requests):
    seen = set()
    for obj, mod, required in _required_trees(holder, deps, render):
        tree = mod.node_group
        evaluated = obj.evaluated_get(deps)
        current_tree = tree.evaluated_get(deps) if tree.animation_data else tree
        for node in tree.nodes:
            if node in seen or not is_stream_input(node, holder):
                continue
            channel = _channel(node, sources, pending, bound)
            # A copy can carry the prospective ID, but only the queued instance
            # is allowed to request that binding before the import commits.
            if channel is None or (node not in pending and channel.channel.identifier in incoming):
                continue
            # An empty list means the import exists but is hidden or excluded.
            # A missing binding has no RAM node left and can release its range.
            requests.setdefault(channel.binding, [])
            if not required:
                continue
            current = current_tree.nodes.get(node.name, node) if current_tree != tree else node
            control = inclusion_control(evaluated.modifiers.get(mod.name, mod), current)
            # A computed field cannot be ruled out on the CPU, even if disconnected.
            if control is not None and not getattr(*control):
                continue
            seen.add(node)
            yield channel, node, current, evaluated.matrix_world


def collect(channels, *, holder, deps, render, placement, clips, offset, origin, pending, recipes):
    """Snapshot controls and transforms. Binding, budgeting and delivery happen elsewhere."""
    sources = {c.channel.identifier: c for c in channels}
    bound = {r.instance: c for c in channels for r in c.requests if r.node is not None}
    requests: dict[int, list[GridRequest]] = {}

    def add(channel, node, recipe, world, mode, affine):
        data = channel.channel.data
        frame = min(data.frame_start + offset, data.frame_end)
        view = None
        visible = True
        if clips and affine is not None:
            view = Frustum([clip @ world @ Matrix(affine) for clip in clips])
            levels = channel.levels if mode == "Multiscale" else [channel.static_level]
            visible = any(view.classify(*level.bounds) >= 0 for level in levels)
        instance = node.as_pointer() if node is not None else recipe
        requests.setdefault(channel.binding, []).append(
            GridRequest(node, recipe, frame, mode, affine, view, visible, instance))

    if holder is not None:
        incoming = set(pending.values()) | {key for key, _ in recipes}
        instances = _instances(holder, deps, render, sources, pending, incoming, bound, requests)
        for channel, node, current, world in instances:
            if node in pending:
                # The prospective binding has not yet been written to this exact node.
                affine = channel.channel.data.holder_affine(origin)
                world = placement
            else:
                try:
                    affine = calibration.read(current)
                except ValueError:
                    affine = None  # Custom links require an uncropped view within budget.
            mode = channel.mode if node in pending else current.inputs["Scale Mode"].default_value
            add(channel, node, None, world, mode, affine)

    for key, recipe in recipes:
        channel = sources[key]
        add(channel, None, recipe, placement, channel.mode, channel.channel.data.holder_affine(origin))
    return requests
