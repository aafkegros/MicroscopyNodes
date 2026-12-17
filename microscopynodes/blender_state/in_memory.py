"""Live, session-only streams for MicroscopyNodes volume and surface objects."""
import time

import bpy
import numpy as np
from mathutils import Matrix

from ..blender_objects.holder import Holder
from ..blender_objects.base import apply_volume_metadata
from ..file_to_array import dataset_options
from ..handle_blender_structs.keyframe_handling import (
    REQUESTED_FRAME, dataset_frame_bounds, holder_frame_socket,
)
from ..handle_blender_structs.node_handling import get_min_gn
from ..handle_blender_structs.units import unit_label_from_value
from ..io.multiscale import (
    BlockCache, Frustum, Level, ViewBudgetExceeded, plan_dynamic, plan_view,
)
from ..io.volume import NR_HIST_BINS, PREVIEW_SAMPLES, normalize_preview, preview_import, volume_metadata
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
    return Frustum(projection @ cam.matrix_world.normalized().inverted() @ grid_to_world, halo)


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
    return Frustum(view.perspective_matrix @ grid_to_world, halo)


def _scale_label(data, level):
    # The applied step already includes the pyramid spacing and any extra stride.
    xyz = np.linalg.norm(data.affine_matrix[:3, :3], axis=0) * level.step
    unit = unit_label_from_value(data.unit)
    if not unit:
        xyz *= data.unit
        unit = "m"
    size = " × ".join(f"{value:.4g}" for value in xyz)
    path = level.source["path"] if level.source else None
    return f"{path} · {size} {unit}" if path else f"{size} {unit}"


class ChannelStream:
    """One volume buffer and one chunk cache, even when both outputs are enabled."""

    def __init__(self, channel, options, dynamic):
        self.channel = channel
        data = channel.data
        reference = next(item for item in options
                         if item.dataset_resolution == data.dataset_resolution)
        self.mode = "Multiscale" if dynamic else "Static Scale"
        self.static_level = Level.from_channel(reference, reference)
        self.levels = [self.static_level if item is reference else Level.from_channel(item, reference)
                       for item in options if item.min_rescale_xyz == (1., 1., 1.)]
        self.levels.sort(key=lambda level: np.prod(level.step))
        self.pending = None
        self.vertex_offset = 0
        self.values = None
        self.nodes = []
        self.key = None
        self.scale_label = None
        self.last_view = None
        self.scale = None
        self.refine = None
        self.coarse = False
        self.error = None

    def refresh(self, view, offset, budget, *, interactive=False, first=False):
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
        state = (self.mode, frame, budget, view.clip.tobytes() if view else None)
        if state == self.last_view and (interactive or self.pending is None):
            return
        try:
            if self.mode == "Multiscale":
                plan = plan_dynamic(self.levels, view, budget)
            else:
                plan = plan_view([self.static_level], view, budget)
            self.error = None
        except ViewBudgetExceeded as exc:
            self.error = str(exc)
            plan = None
        self.coarse = False
        # Only stage a coarse view if it saves actual source reads.
        if first and plan and self.mode == "Multiscale" and plan.level is not self.levels[-1]:
            try:
                coarse = plan_view(self.levels[-1:], view, budget)
                if coarse and len(coarse.blocks) < len(plan.blocks):
                    plan = coarse
                    self.coarse = True
            except ViewBudgetExceeded:
                pass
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

        sample = not bpy.app.background and values.size > PREVIEW_SAMPLES
        self.scale, metadata = normalize_preview(values, self.scale, sample=sample)
        if metadata is not None:
            for kind in ("volume", "surface"):
                if getattr(self.channel.viz, kind):
                    setattr(self.channel.generated, kind, preview_import(self.channel.data, self.mode, metadata))
            for node in self.nodes:
                apply_volume_metadata(node, metadata)
        self.values = values.ravel(order="F")
        if self.coarse:
            # The next timer tick requests the target level with its own range.
            self.coarse = False
            self.last_view = self.scale = None
        elif metadata and sample and self.scale:
            self.refine = (self.values, -1. if values.min() < 0 else 0.)
        self.shape = values.shape
        self.key = key
        self.next_label = _scale_label(self.channel.data, plan.level) if plan else "culled"
        if plan and "t" in self.channel.data.axes_order:
            self.next_label = f"t={key[0]} · {self.next_label}"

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
        self.slice_cube = None
        self.registration = next(streams.registrations)
        self.reader = streams.pool.reader
        self.retrying_read = False
        self.last_budget = None
        self.fast_until = 0.
        self.channels = []
        if any(ch.viz.labelmask for ch in model.channels):
            raise ValueError("In RAM supports volumes and surfaces. Deselect label masks.")
        source = model.channels[0].data
        self.parallel = source.source.startswith(("https://", "http://", "s3://"))
        options = dataset_options(source.source, source.source_axes_order or source.axes_order)
        for ch in model.channels:
            if ch.viz.volume or ch.viz.surface:
                choices = [option.channels[ch.data.ix].data for option in options]
                self.channels.append(ChannelStream(ch, choices, model.dynamic_scale))
        if not self.channels:
            raise ValueError("Enable a volume or surface for In RAM")

    def begin_preview(self, holder, model):
        """Plan without changing an existing holder or creating a placeholder."""
        self.holder = holder
        self.parallel = True
        self.deadline = time.monotonic() + 120
        self.frame_start, self.frame_end = dataset_frame_bounds(model)
        if holder is None:
            from .scene import Scene
            scene = Scene(self.scene)
            scene.resolve_auto_import_scale(model)
            scale = float(model.channels[0].data.unit) / scene.output_scale
            self.placement = Matrix.Scale(scale, 4)
            extent = model.intermediate_bbox[2] * scale
            self.placement.translation = -np.asarray(scene.scene_model.import_transform) * extent
        self.refresh(interactive=True, store=False)

    def poll_preview(self):
        if any(c.pending for c in self.channels):
            if time.monotonic() >= self.deadline:
                raise TimeoutError("Timed out reading the initial preview")
            self.refresh(interactive=True, store=False)
        return all(c.pending is None for c in self.channels)

    def cancel_preview(self):
        streams.pool.release(self)
        if streams.pool.limits:
            # Drop any partial cache for this unregistered preview.
            self.reader.configure(streams.pool.limits)
        else:
            streams.pool.close()

    def prepare(self, holder):
        self.holder = holder
        if all(c.values is not None for c in self.channels):
            # Recheck the evaluated transform and animation after attachment.
            self.last_budget = None
            return
        bpy.context.view_layer.update()
        # Read before committing to the mesh so a failed read leaves the
        # current holder and reader intact.
        self.refresh(interactive=False, store=False)

    def attach(self, dataset):
        self.scene_uid = self.scene.session_uid
        self.holder_uid = self.holder.session_uid
        self.holder["_MiN_stream_id"] = self.registration
        self.needs_rebind = False
        self._bind_nodes(dataset)
        for channel in self.channels:
            channel.apply_inputs()
        streams.register(self)

    def _bind_nodes(self, dataset):
        self.volume = dataset.volume
        self.slice_cube = dataset.slicecube.object if dataset.slicecube else None
        for channel in self.channels:
            channel.nodes.clear()
            for kind in ("volume", "surface"):
                if getattr(channel.channel.viz, kind):
                    tree = getattr(dataset, kind).node_group
                    node = tree.nodes["IMPORT_" + channel.channel.identifier]
                    channel.nodes.append(node)

    def rebind(self):
        """Undo can replace every RNA reference, including the import nodes."""
        from .dataset import Dataset

        scene = next((s for s in bpy.data.scenes if s.session_uid == self.scene_uid), None)
        if scene is None:
            return False
        holder = next((o for o in scene.objects if o.session_uid == self.holder_uid), None)
        if (holder is None or holder.get("_MiN_stream_id") != self.registration
                or holder.get("_MiN_cache_option") != "IN_RAM"):
            return False
        self.scene, self.holder, self.window = scene, holder, bpy.context.window
        self._bind_nodes(Dataset(holder=holder, scene=scene))
        # The restored mesh and offsets may belong to a different view.
        for channel in self.channels:
            channel.pending = channel.last_view = channel.key = None
            channel.refine = channel.values = channel.scale_label = None
            channel.scale = channel.error = None
        self.needs_rebind = False
        return True

    def store_volume_data(self):
        if not any(channel.values is not None for channel in self.channels):
            return
        Holder.pack_volume_data(self.holder, self.channels)
        if REQUESTED_FRAME in self.holder:
            _, frame = holder_frame_socket(self.holder)
            if frame.value != self.frame_offset:
                frame.value = self.frame_offset
        for channel in self.channels:
            channel.apply_inputs()
        for channel in self.channels:
            if channel.values is not None:
                channel.scale_label = channel.next_label
                channel.values = None

    def refine_histogram(self):
        # Run at lower priority than visible reads. No network access or ramp edits.
        pool = streams.pool
        channel = next((c for c in self.channels if c.refine is not None), None)
        if channel is None or (pool.owner is not self and (pool.waiting or pool.owner)):
            return
        if not pool.acquire(self):
            return
        values, lower = channel.refine
        try:
            if self.reader.active is None:
                self.reader.start_histogram(channel, values, lower, NR_HIST_BINS)
                return
            hist = self.reader.poll()
        except Exception:
            channel.refine = None
            raise
        if hist is None:
            return
        pool.release(self)
        channel.refine = None
        meta = volume_metadata(hist, lower, 1., channel.scale)
        ch = channel.channel
        for kind in ("volume", "surface"):
            if getattr(ch.viz, kind):
                getattr(ch.generated, kind).metadata = meta.copy()
        if ch.viz.volume:
            self.volume.update_histogram(ch, meta["histogram"])

    def pump(self, *, initial=False, store=True):
        """Commit a complete view once. Never mix old and new channel results."""
        reader = self.reader
        pool = streams.pool
        pool.tick()
        batch = [(c, c.pending) for c in self.channels if c.pending is not None]
        if pool.owner is self and isinstance(reader.active, ChannelStream):
            if not batch:
                self.refine_histogram()
                return
            pool.release(self)
        if pool.owner is self and reader.active is not None:
            # Superseding a view returns this dataset to the back of the queue.
            if len(batch) != len(reader.active) or any(
                    channel.pending is not request for channel, request in reader.active):
                pool.release(self)
        if not batch:
            self.retrying_read = False
            pool.release(self)
            # A cached result may already be staged if a Blender write failed.
            if store and any(c.values is not None for c in self.channels):
                self.store_volume_data()
            self.refine_histogram()
            return

        reads = [(plan, key[0], budget // 4)
                 for _, (key, budget, plan) in batch if plan is not None]
        if not reads:
            pool.release(self)
            results = []
        elif initial:
            results = pool.read_initial(self, reads)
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
            except ConnectionError:
                # The pipe closed mid-read. Keep the pending view for one fresh worker.
                pool.release(self)
                if self.retrying_read:
                    self.retrying_read = False
                    raise
                self.retrying_read = True
                return
            except Exception:
                pool.release(self)
                raise
            pool.release(self)
        self.retrying_read = False
        volumes = iter(results)
        for channel, (key, _, plan) in batch:
            channel.apply(key, plan, next(volumes) if plan is not None else None)
            channel.pending = None
        if store:
            self.store_volume_data()

    def _world_to_cube(self, deps):
        # A reload can request a preview before the new stream is attached.
        if self.slice_cube is None and self.holder is not None:
            self.slice_cube = next((child for child in self.holder.children
                                    if (mod := get_min_gn(child)) and "slicecube" in mod.name.lower()), None)
        if self.slice_cube is None:
            return None
        try:
            return self.slice_cube.evaluated_get(deps).matrix_world.inverted()
        except ReferenceError:
            self.slice_cube = None
        except ValueError:
            # A zero scale has no inverse. Keep the view readable during edits.
            return None

    def refresh(self, *, interactive, store=True, budget=None, render_graph=None):
        if not interactive:
            streams.pool.release(self)
        prefs = addon_preferences()
        deps = render_graph if render_graph is not None else bpy.context.evaluated_depsgraph_get()
        culling = prefs.ram_view
        if culling == "AUTO":
            culling = "CAMERA" if render_graph is not None else "VIEWPORT"
        if self.holder is None:
            placement = self.placement
            offset = max(0, min(self.scene.frame_current, self.frame_end) - self.frame_start)
        else:
            holder = self.holder.evaluated_get(deps)
            placement = holder.matrix_world
            if REQUESTED_FRAME in holder:
                offset = max(0, int(holder[REQUESTED_FRAME]))
            else:
                offset = int(holder_frame_socket(holder)[1].value)
        self.frame_offset = offset
        if budget is None:
            budget = streams.budget_for(self)
        initial = not interactive and not store and self.parallel
        self.last_budget = budget
        world_to_cube = self._world_to_cube(deps) if prefs.ram_slice_cube else None
        for channel in self.channels:
            matrix = placement @ Matrix(channel.channel.data.affine)
            view = None
            if culling == "CAMERA":
                view = camera_filter(self.scene, deps, matrix)
            elif culling == "VIEWPORT" and not bpy.app.background:
                view = viewport_filter(self.window, matrix)
                if view is None:
                    if channel.key is None:
                        raise ValueError("Open a 3D viewport or choose Camera or Off for culling")
                    channel.pending = channel.last_view = None
                    continue
            if world_to_cube is not None:
                # Match the shader and Geometry Nodes box in local [-1, 1] coordinates.
                cube = np.asarray(world_to_cube @ matrix)
                view = Frustum(cube if view is None else (view.clip, cube))
            previous_view = channel.last_view
            channel.refresh(view, offset, budget,
                            interactive=interactive or initial, first=interactive and not store)
            if interactive and previous_view != channel.last_view:
                self.fast_until = time.monotonic() + .5
        if interactive or initial:
            self.pump(initial=initial, store=store)
        elif store:
            self.store_volume_data()
