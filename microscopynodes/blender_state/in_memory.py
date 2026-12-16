"""Live, session-only streams for MicroscopyNodes volume and surface objects."""
import time

import bpy
import numpy as np
from mathutils import Matrix

from ..blender_objects.holder import Holder
from ..blender_objects.base import apply_volume_metadata
from ..file_to_array import dataset_options
from ..handle_blender_structs.keyframe_handling import holder_frame_socket
from ..io.multiscale import (
    BlockCache, Frustum, Level, ViewBudgetExceeded, plan_dynamic, plan_view,
)
from ..io.volume import normalize_preview, preview_import
from ..ui.preferences import addon_preferences
from . import streams


def camera_filter(scene, depsgraph, grid_to_world, halo=0):
    """Conservative frustum test on voxel boxes, expanded for interpolation."""
    if scene.camera is None:
        raise ValueError("Camera culling needs an active scene camera")
    cam = scene.camera.evaluated_get(depsgraph)
    if cam.data.type not in {"PERSP", "ORTHO"}:
        raise ValueError("Use a perspective or orthographic camera for culling")
    render = scene.render
    projection = cam.calc_matrix_camera(
        depsgraph, x=render.resolution_x, y=render.resolution_y,
        scale_x=render.pixel_aspect_x, scale_y=render.pixel_aspect_y,
    )
    pixels = tuple(max(1, n * render.resolution_percentage // 100)
                   for n in (render.resolution_x, render.resolution_y))
    return Frustum(projection @ cam.matrix_world.normalized().inverted() @ grid_to_world,
                   pixels, halo)


def viewport_filter(window, grid_to_world, halo=0):
    """Use the largest 3D View in this window, even when called from a Text Editor."""
    areas = [a for a in window.screen.areas if a.type == "VIEW_3D"]
    if not areas:
        return None
    area = max(areas, key=lambda a: a.width * a.height)
    space = area.spaces.active
    views = space.region_quadviews or [space.region_3d]
    view = views[-1]  # The navigable perspective pane in quad view.
    if view is None:
        return None
    region = [r for r in area.regions if r.type == "WINDOW"][-1]
    return Frustum(view.perspective_matrix @ grid_to_world, (region.width, region.height), halo)


class ChannelStream:
    """One sample buffer and one chunk cache, even when both outputs are enabled."""

    def __init__(self, channel, options, dynamic):
        self.channel = channel
        data = channel.data
        reference = next(item for item in options
                         if item.dataset_resolution == data.dataset_resolution)
        self.mode = "Multiscale" if dynamic else "Static Scale"
        self.previous_level = None
        self.static_level = Level.from_channel(reference, reference)
        self.levels = [self.static_level if item is reference else Level.from_channel(item, reference)
                       for item in options if item.min_rescale_xyz == (1., 1., 1.)]
        self.levels.sort(key=lambda level: np.prod(level.step))
        self.pending = None
        self.vertex_offset = 0
        self.values = None
        self.nodes = []
        self.key = None
        self.last_view = None
        self.scale = None
        self.error = None

    def refresh(self, view, offset, budget, ratio, *, interactive=False):
        data = self.channel.data
        frame = min(data.frame_start + offset, data.frame_end)
        # A channel has one packed buffer shared between volume and surface.
        # Editing either import node changes the reader for both.
        sockets = [node.inputs["Scale Mode"] for node in self.nodes]
        for socket in sockets:
            if socket.default_value != self.mode:
                self.mode = socket.default_value
                for other in sockets:
                    if other.default_value != self.mode:
                        other.default_value = self.mode
                break
        state = (self.mode, frame, budget, ratio, view.pixels if view else None,
                 view.clip.tobytes() if view else None)
        if state == self.last_view and (interactive or self.pending is None):
            return
        try:
            if self.mode == "Multiscale":
                plan = plan_dynamic(self.levels, view, budget, ratio, self.previous_level)
                self.previous_level = plan.level if plan else None
            else:
                self.previous_level = None
                plan = plan_view([self.static_level], view, budget, ratio)
            self.error = None
        except ViewBudgetExceeded as exc:
            self.error = str(exc)
            plan = None
        key = (frame, plan.level.name, plan.blocks) if plan else ()
        self.last_view = state
        if self.key == key:
            self.pending = None
            return
        if interactive:
            # Small pans within the same blocks do not invalidate useful work.
            if self.pending is None or self.pending[:2] != (key, budget):
                self.pending = (key, budget, plan)
                self.ready_at = time.monotonic() + 0.04 if plan else 0.
            return
        self.pending = None
        values = plan.read(frame, BlockCache(), 0) if plan else None
        self.apply(key, plan, values)

    def apply(self, key, plan, values):
        if plan:
            self.step = plan.level.step
            self.origin = tuple(np.asarray(plan.lo) * self.step + plan.level.offset)
        else:
            values = np.zeros((1, 1, 1), dtype="f4")
            self.step = (1., 1., 1.)
            self.origin = (0., 0., 0.)

        self.scale, metadata = normalize_preview(values, self.scale)
        if metadata is not None:
            for kind in ("volume", "surface"):
                if getattr(self.channel.viz, kind):
                    setattr(self.channel.generated, kind, preview_import(self.channel.data, self.mode, metadata))
            for node in self.nodes:
                apply_volume_metadata(node, metadata)
        self.values = values.ravel(order="F")
        self.shape = values.shape
        self.key = key

    def apply_inputs(self):
        for node in self.nodes:
            node.inputs["Vertex Offset"].default_value = self.vertex_offset
            node.inputs["Grid Origin"].default_value = self.origin
            node.inputs["Voxel Size"].default_value = self.step
            for axis, n in zip("XYZ", self.shape):
                node.inputs["Size " + axis].default_value = n


class StreamingDataset:
    def __init__(self, context, model):
        self.scene, self.window = context.scene, context.window
        self.registration = next(streams.registrations)
        self.reader = streams.pool.reader
        self.last_budget = None
        self.fast_until = 0.
        self.channels = []
        if any(ch.viz.labelmask for ch in model.channels):
            raise ValueError("In RAM supports volumes and surfaces. Deselect label masks.")
        source = model.channels[0].data
        options = dataset_options(source.source, source.source_axes_order or source.axes_order)
        for ch in model.channels:
            if ch.viz.volume or ch.viz.surface:
                choices = [option.channels[ch.data.ix].data for option in options]
                self.channels.append(ChannelStream(ch, choices, model.dynamic_scale))
        if not self.channels:
            raise ValueError("Enable a volume or surface for In RAM")

    def prepare(self, holder):
        self.holder = holder
        bpy.context.view_layer.update()
        # Read before committing to the mesh so a failed read leaves the
        # current holder and reader intact.
        self.refresh(interactive=False, store=False)

    def attach(self, dataset):
        for channel in self.channels:
            for kind in ("volume", "surface"):
                if getattr(channel.channel.viz, kind):
                    tree = getattr(dataset, kind).node_group
                    node = tree.nodes["IMPORT_" + channel.channel.identifier]
                    channel.nodes.append(node)
            channel.apply_inputs()
        streams.register(self)

    def store_samples(self):
        if not any(channel.values is not None for channel in self.channels):
            return
        Holder.pack_samples(self.holder, self.channels)
        for channel in self.channels:
            channel.values = None
            channel.apply_inputs()

    def pump(self):
        """Commit a complete view once. Never mix old and new channel results."""
        reader = self.reader
        pool = streams.pool
        pool.tick()
        batch = [(c, c.pending) for c in self.channels if c.pending is not None]
        if pool.owner is self and reader.active is not None:
            # Superseding a view returns this dataset to the back of the queue.
            if len(batch) != len(reader.active) or any(
                    channel.pending is not request for channel, request in reader.active):
                pool.release(self)
        if not batch:
            pool.release(self)
            return

        reads = [(plan, key[0], budget // 4)
                 for _, (key, budget, plan) in batch if plan is not None]
        if not reads:
            pool.release(self)
            results = []
        else:
            if not pool.acquire(self):
                return
            try:
                if reader.active is None:
                    reader.start(batch, reads, ready_at=max(c.ready_at for c, _ in batch),
                                 dataset=self.registration)
                    return
                results = reader.poll()
                if results is None:
                    return
            except Exception:
                pool.release(self)
                raise
            pool.release(self)
        samples = iter(results)
        for channel, (key, _, plan) in batch:
            channel.apply(key, plan, next(samples) if plan is not None else None)
            channel.pending = None
        self.store_samples()

    def refresh(self, *, interactive, store=True, budget=None):
        if not interactive:
            streams.pool.release(self)
        prefs = addon_preferences()
        deps = bpy.context.evaluated_depsgraph_get()
        holder = self.holder.evaluated_get(deps)
        _, frame = holder_frame_socket(holder)
        if budget is None:
            budget = streams.budget_for(self)
        self.last_budget = budget
        for channel in self.channels:
            matrix = holder.matrix_world @ Matrix(channel.channel.data.affine)
            view = None
            if prefs.ram_view == "CAMERA":
                view = camera_filter(self.scene, deps, matrix)
            elif prefs.ram_view == "VIEWPORT" and not bpy.app.background:
                view = viewport_filter(self.window, matrix)
                if view is None:
                    if channel.key is None:
                        raise ValueError("Open a 3D viewport or choose Camera or Off for culling")
                    channel.pending = channel.last_view = None
                    continue
            previous_view = channel.last_view
            channel.refresh(view, int(frame.value), budget, prefs.ram_pixel_ratio,
                            interactive=interactive)
            if interactive and previous_view != channel.last_view:
                self.fast_until = time.monotonic() + .5
        if interactive:
            self.pump()
        elif store:
            self.store_samples()
