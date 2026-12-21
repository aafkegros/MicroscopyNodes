"""Live, session-only streams for MicroscopyNodes volume and surface objects."""
from copy import copy
import time

import bpy
import numpy as np
from mathutils import Matrix

from ..blender_objects.channels import inclusion_control
from ..blender_objects.holder import Holder
from ..nodes.geometry import affine as calibration
from ..nodes.geometry.builders import apply_volume_metadata
from ..nodes.shader.histogram import update_histogram
from ..file_to_array.options import read_source_options
from ..handle_blender_structs.keyframe_handling import (
    REQUESTED_FRAME, dataset_frame_bounds, holder_frame_socket,
)
from ..handle_blender_structs.node_handling import get_min_gn
from ..handle_blender_structs.units import unit_label_from_value
from ..io.multiscale import (
    BlockCache, Frustum, Level, ViewBudgetExceeded, plan_dynamic, plan_view,
)
from ..io.volume import NR_HIST_BINS, HISTOGRAM_SAMPLE_SIZE, normalize_volume, ram_import, volume_metadata
from ..ui.preferences import addon_preferences
from . import streams


def _camera_projection(scene, depsgraph):
    """Map world coordinates to the evaluated camera clip space."""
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
    return projection @ cam.matrix_world.normalized().inverted()


def _viewport_projection(window):
    """Use the largest 3D View in this window, even when called from a Text Editor."""
    if bpy.app.background or window is None or window.screen is None:
        return None
    areas = [a for a in window.screen.areas if a.type == "VIEW_3D"]
    if not areas:
        return None
    area = max(areas, key=lambda a: a.width * a.height)
    space = area.spaces.active
    views = space.region_quadviews or [space.region_3d]
    view = views[-1]  # The navigable perspective pane in quad view.
    return view.perspective_matrix if view else None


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
        self.view = None
        self.visible = True
        self.pending = None
        self.vertex_offset = 0
        self.values = None
        self.nodes = []
        self.enabled = True  # Before attachment the import selection is authoritative.
        self.key = None
        self.scale_label = None
        self.last_view = None
        self.scale = None
        self.refine = None
        self.error = None

    @classmethod
    def from_source(cls, channel, dynamic, options_by_source):
        """Resolve this channel's levels, sharing discovery only within one source."""
        data = channel.data
        key = (data.source, data.source_axes_order or data.axes_order)
        choices = (data,) if data.is_anonymous else data._source_levels
        if not choices:
            if key not in options_by_source:
                options_by_source[key] = read_source_options(data.source, addon_preferences(), axes_order=key[1])
            choices = [option.sources[data.ix] for option in options_by_source[key]]
        stream = cls(channel, choices, dynamic)
        for level in [stream.static_level, *stream.levels]:
            level.source["slot"] = channel.slot
        return stream

    def for_replacement(self, channel):
        """Reuse packed samples by offset without modifying the running stream."""
        staged = copy(self)
        staged.channel = channel
        staged.nodes = []
        staged.pending = staged.last_view = staged.values = None
        return staged

    def _sync_mode(self):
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

    def plan(self, view, offset, budget):
        """Queue a changed view without reading any voxels."""
        data = self.channel.data
        frame = min(data.frame_start + offset, data.frame_end)
        state = (self.mode, frame, budget, view.clip.tobytes() if view else None) if self.visible else ()
        if state == self.last_view:
            return
        try:
            if not self.visible:
                self.refine = plan = None
            elif self.mode == "Multiscale":
                plan = plan_dynamic(self.levels, view, budget)
            else:
                plan = plan_view([self.static_level], view, budget)
            self.error = None
        except ViewBudgetExceeded as exc:
            self.error = str(exc)
            plan = None
        key = (frame, plan.level.name, plan.blocks) if plan else ()
        self.last_view = state
        if self.key == key:
            self.pending = None
        elif self.pending is None or self.pending[:2] != (key, budget):
            # Small pans within the same blocks do not invalidate useful work.
            self.pending = (key, budget, plan)
            self.ready_at = time.monotonic() + 0.04 if plan else 0.

    def apply(self, key, plan, values):
        if plan:
            self.step = plan.level.step
            self.origin = tuple(np.asarray(plan.lo) * self.step + plan.level.offset)
        else:
            values = np.zeros((1, 1, 1), dtype="f4")
            self.step = (1., 1., 1.)
            self.origin = (0., 0., 0.)

        sample = not bpy.app.background and values.size > HISTOGRAM_SAMPLE_SIZE
        self.scale, metadata = normalize_volume(values, self.scale, sample=sample)
        if metadata is not None:
            self.channel.products["grid"] = ram_import(self.channel.data, self.mode, metadata)
            for node in self.nodes:
                apply_volume_metadata(node, metadata)
        self.values = values.ravel(order="F")
        if metadata and sample and self.scale:
            self.refine = (self.values, -1. if values.min() < 0 else 0.)
        self.shape = values.shape
        self.key = key
        self.next_label = _scale_label(self.channel.data, plan.level) if plan else "culled"
        if plan and "t" in self.channel.data.axes_order:
            self.next_label = f"t={key[0]} · {self.next_label}"

    def apply_inputs(self, nodes=None):
        for node in self.nodes if nodes is None else nodes:
            node.inputs["Vertex Offset"].default_value = self.vertex_offset
            node.inputs["Grid Origin"].default_value = self.origin
            node.inputs["Voxel Size"].default_value = self.step
            for axis, n in zip("XYZ", self.shape):
                node.inputs["Size " + axis].default_value = n


class StreamingDataset:
    def __init__(self, context, model, *, previous=None, replacing=()):
        self.scene, self.window = context.scene, context.window
        self.holder_uid = None
        self.slice_cube = None
        self.dataset_origin = model.dataset_origin_world
        self.registration = next(streams.registrations)
        self.reader = streams.pool.reader
        self.retrying_read = False
        self.last_budget = None
        self.fast_until = 0.
        self.channels = []
        if any("label_mesh" in ch.products for ch in model.channels):
            raise ValueError("In RAM supports volumes and surfaces. Deselect label masks.")
        if previous is not None:
            # Retain readers and packed offsets only for live bindings. A staged
            # job must not edit the active stream or its metadata on cancellation.
            from .dataset import Dataset
            from .sources import source_id
            live = {source_id(n): n for n in Dataset.from_holder(previous.holder)._imports()
                    if n not in replacing and not n.get("_MiN_unloaded") and "Source" in n.inputs
                    and n.inputs["Source"].default_value == "In RAM"}
            self.dataset_origin = previous.dataset_origin
            for old in previous.channels:
                if old.channel.identifier in live:
                    products = {"grid": old.channel.products["grid"].model_copy(deep=True)}
                    ch = old.channel.model_copy(update={"products": products})
                    # Staging has no attached nodes yet. Plan retained samples
                    # against their current calibration, even after an affine edit.
                    try:
                        affine = calibration.absolute(live[ch.identifier])
                    except ValueError:
                        # Keep a staged model for a custom link the CPU cannot evaluate.
                        pass
                    else:
                        ch.data = ch.data.model_copy(update={"affine": affine.tolist()})
                    self.channels.append(old.for_replacement(ch))
        options_by_source = {}
        for ch in model.channels:
            if "grid" in ch.products:
                self.channels.append(ChannelStream.from_source(ch, model.dynamic_scale, options_by_source))
        if not self.channels:
            raise ValueError("Enable a volume or surface for In RAM")

    def begin_load(self, holder, model, *, interactive=True, pending_imports=(), append=False):
        """Plan without changing an existing holder or creating a placeholder."""
        # A blank Dataset already has a holder, but its transform and frame
        # input are placeholders until the first batch is applied.
        self.holder = holder
        self.frame_start, self.frame_end = dataset_frame_bounds(model, holder if append else None)
        if append and holder is not None:
            self.sync_imports(pending_imports=pending_imports, staging=True)
            if not pending_imports:
                incoming = {ch.identifier for ch in model.channels}
                for channel in self.channels:
                    if channel.channel.identifier in incoming:
                        channel.enabled = True
        if holder is None or (append and Holder.DATASET_INPUT_SCALE not in holder):
            self.holder = None
            from .scene import Scene
            scene = Scene(self.scene)
            scene._resolve_auto_import_scale(model)
            scale, offset = scene.scene_model.import_placement(
                model.channels[0].data.unit, model.intermediate_bbox)
            self.placement = Matrix.Scale(scale, 4)
            self.placement.translation = offset
        return self.refresh(interactive=interactive)

    def drop_source(self, identifier):
        """Repack remaining samples when an import joins another live binding."""
        streams.pool.release(self)
        self.channels = [c for c in self.channels if c.channel.identifier != identifier]
        Holder.pack_volume_data(self.holder, self.channels)
        self.sync_imports()
        for channel in self.channels:
            channel.apply_inputs()

    def cancel_load(self):
        streams.pool.release(self)
        if streams.pool.limits:
            # Drop any partial cache for this unregistered stream.
            self.reader.configure(streams.pool.limits)
        else:
            streams.pool.close()

    def attach(self, dataset):
        self.scene_uid = self.scene.session_uid
        self.holder_uid = self.holder.session_uid
        self.needs_rebind = False
        self._bind_nodes(dataset)
        for channel in self.channels:
            channel.apply_inputs()
        streams.register(self)
        self.holder["_MiN_stream_id"] = self.registration

    def _bind_nodes(self, dataset):
        cube = dataset.slicecube
        self.slice_cube = cube.object if cube else None
        self.sync_imports()

    def sync_imports(self, render_graph=None, *, pending_imports=(), staging=False):
        """One buffer per source, shared by every live RAM import using it."""
        sources = {c.channel.identifier: c for c in self.channels}
        bound = set()
        for channel in self.channels:
            for node in channel.nodes:
                try:
                    bound.add(node.as_pointer())
                except ReferenceError:
                    pass  # The user removed this instance.
        for channel in self.channels:
            channel.enabled = False
            channel.nodes.clear()

        trees = {}
        required = set()
        for obj in self.holder.children:
            mod = get_min_gn(obj)
            if mod is None or mod.node_group is None:
                continue
            trees[obj] = mod
            visible = (not obj.evaluated_get(render_graph).hide_render if render_graph is not None
                       else not (obj.hide_viewport or obj.hide_get()))
            if visible:
                required.add(obj)
        # A visible surface may read a grid from a hidden volume.
        pending = list(required)
        while pending:
            for node in trees[pending.pop()].node_group.nodes:
                if node.bl_idname == "GeometryNodeObjectInfo":
                    other = node.inputs["Object"].default_value
                    if other in trees and other not in required:
                        required.add(other)
                        pending.append(other)

        for obj in required:
            mod = trees[obj]
            tree = mod.node_group
            for node in tree.nodes:
                if (node.bl_idname != "GeometryNodeGroup"
                        or "Vertex Offset" not in node.inputs or "Include" not in node.inputs
                        or "Holder" not in node.inputs or node.inputs["Holder"].default_value != self.holder
                        or "Source" not in node.inputs):
                    continue
                # During editor preparation the requested nodes still have
                # placeholder inputs. Their live Include controls already apply.
                if node not in pending_imports and (
                        node.get("_MiN_unloaded") or node.inputs["Source"].default_value != "In RAM"):
                    continue
                # Staging uses the prospective ID without changing the live node.
                key = (pending_imports[node] if node in pending_imports else
                       node.get("_MiN_source_id", node.name.removeprefix("IMPORT_")))
                channel = sources.get(key)
                if (channel is None and "_MiN_source_id" not in node
                        and "original_path" in node.inputs and "channel_ix" in node.inputs):
                    # An independently created instance may have no managed ID.
                    matches = [c for c in self.channels
                               if c.channel.data.source == node.inputs["original_path"].default_value
                               and c.channel.data.ix == node.inputs["channel_ix"].default_value]
                    if len(matches) == 1:
                        channel = matches[0]
                if channel is None:
                    continue
                # Check the instance itself, even when disconnected or duplicated.
                # A computed Include stays resident because GN evaluates its field.
                current = node
                if tree.animation_data:
                    deps = render_graph or bpy.context.evaluated_depsgraph_get()
                    current = tree.evaluated_get(deps).nodes.get(node.name, node)
                evaluated_mod = mod
                if current.inputs["Include"].is_linked and (render_graph is not None or obj.animation_data):
                    deps = render_graph or bpy.context.evaluated_depsgraph_get()
                    evaluated_mod = obj.evaluated_get(deps).modifiers[mod.name]
                control = inclusion_control(evaluated_mod, current)
                if control is None or getattr(*control):
                    channel.enabled = True
                    if staging:
                        if node not in pending_imports:
                            channel.mode = node.inputs["Scale Mode"].default_value
                        continue  # Bind and write sockets only after successful preparation.
                    channel.nodes.append(node)
                    # A second instance can join while the buffer stays unchanged.
                    if node.as_pointer() not in bound and channel.key:
                        channel.apply_inputs([node])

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
        self._bind_nodes(Dataset._from_scene(scene, holder))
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
                if channel.key:  # A cleared grid can still have a budget error.
                    channel.error = None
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
        ch.products["grid"].metadata = meta
        # The same grid can feed a surface, a volume or both.
        from .dataset import Dataset
        volume = Dataset._from_scene(self.scene, self.holder).volume
        if volume.exists and volume.object.data.materials and volume._import_node(ch) is not None:
            update_histogram(volume.material.node_tree, ch.identifier, meta["histogram"])

    def _batch(self):
        # Culled channels participate in the commit but need no read.
        batch = [(c, c.pending) for c in self.channels if c.pending is not None]
        reads = [(plan, key[0], budget // 4)
                 for stream, (key, budget, plan) in batch
                 if plan is not None and not stream.channel.data.is_anonymous]
        return batch, reads

    @staticmethod
    def _apply_batch(batch, results):
        volumes = iter(results)
        # Finish local reads before committing any part of a mixed batch.
        staged = []
        for stream, (key, budget, plan) in batch:
            if plan is None:
                values = None
            elif stream.channel.data.is_anonymous:
                values = plan.read(key[0], BlockCache(), budget // 4)
            else:
                values = next(volumes)
            staged.append((stream, key, plan, values))
        for stream, key, plan, values in staged:
            stream.apply(key, plan, values)
            stream.pending = None

    def loading_status(self):
        scale = streams._loaded_scale(self.channels)
        for channel in self.channels:
            if channel.pending and channel.pending[0] and "t" in channel.channel.data.axes_order:
                requested = channel.pending[0][0]
                return f"Loading t={requested} · Showing {scale}" if scale else f"Loading t={requested}"
        return f"Loading… {scale}".rstrip()

    def _read_now(self):
        """Renders and background imports must finish before Blender continues."""
        streams.pool.release(self)
        batch, reads = self._batch()
        results = streams.pool.read_sync(self, reads) if reads else []
        self._apply_batch(batch, results)

    def refresh(self, *, interactive=True, budget=None, render_graph=None):
        if budget is None:
            self.prepare_view(render_graph)
            budget = streams.budget_for(self)
        self.last_budget = budget
        for channel in self.channels:
            previous_view = channel.last_view
            channel.plan(channel.view, self.frame_offset, budget)
            if previous_view != channel.last_view:
                self.fast_until = time.monotonic() + .5
        return self.pump(interactive=interactive)

    def pump(self, *, interactive=True):
        """Stage a complete batch. Only attached streams can update the holder."""
        if interactive:
            self._poll_reads()
            if any(c.pending is not None for c in self.channels):
                return False
        else:
            self._read_now()
        if self.holder_uid is not None:
            self.store_volume_data()
        elif interactive:
            # Recheck the final placement and animation when the holder is attached.
            self.last_budget = None
        return True

    def _poll_reads(self):
        reader = self.reader
        pool = streams.pool
        pool.tick()
        batch, reads = self._batch()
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
            self.refine_histogram()
            return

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
        self._apply_batch(batch, results)

    def _world_to_cube(self, deps):
        # A reload can plan a read before the new stream is attached.
        if self.slice_cube is None and self.holder is not None:
            self.slice_cube = next((
                child for child in self.holder.children
                if (mod := get_min_gn(child))
                and mod.name.lower() == "[microscopy nodes slicecube]"
                and mod.node_group is None
            ), None)
        if self.slice_cube is None:
            return None
        try:
            return self.slice_cube.evaluated_get(deps).matrix_world.inverted()
        except ReferenceError:
            self.slice_cube = None
        except ValueError:
            # A zero scale has no inverse. Keep the view readable during edits.
            return None

    def prepare_view(self, render_graph=None) -> None:
        """Determine visibility before dividing RAM or choosing a resolution."""
        if self.holder_uid is not None:
            self.sync_imports(render_graph)
        prefs = addon_preferences()
        deps = render_graph if render_graph is not None else bpy.context.evaluated_depsgraph_get()
        culling = prefs.ram_view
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
        # Share the world-to-clip transforms. Each channel still has its own affine.
        clips = []
        if culling == "CAMERA" or (culling == "AUTO" and render_graph is not None):
            clips.append(_camera_projection(self.scene, deps))
        elif culling == "AUTO":
            # A maximized editor can hide every viewport. Plan the full extent
            # within budget and check for a viewport again on the next refresh.
            projection = _viewport_projection(self.window)
            if projection is not None:
                clips.append(projection)
        if prefs.ram_slice_cube:
            cube = self._world_to_cube(deps)
            if cube is not None:
                clips.append(cube)

        holder_clips = [clip @ placement for clip in clips]
        for channel in self.channels:
            channel._sync_mode()
            channel.view = None
            channel.visible = channel.enabled
            if holder_clips and channel.enabled:
                # All uses of a source share calibration. During staging the
                # new source has no bound matrix yet.
                if not channel.nodes:
                    affine = Matrix(channel.channel.data.holder_affine(self.dataset_origin))
                else:
                    try:
                        affine = Matrix(calibration.read(channel.nodes[0]))
                    except ValueError:
                        # Custom GN links can only be evaluated by Blender. Keep the full view.
                        continue
                channel.view = Frustum([clip @ affine for clip in holder_clips])
                levels = channel.levels if channel.mode == "Multiscale" else [channel.static_level]
                channel.visible = any(channel.view.classify(*level.bounds) >= 0 for level in levels)
