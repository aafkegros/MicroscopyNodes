"""Live, session-only streams for MicroscopyNodes volume and surface objects."""
from copy import copy
import time

import bpy
import databpy as db
import numpy as np
from mathutils import Matrix

from ..blender_objects.holder import Holder
from ..nodes.geometry.builders import apply_volume_metadata
from ..nodes.geometry.utilities._import_access import applied_settings, reference_level, scale_mode
from ..file_to_array.options import read_source_options
from ..handle_blender_structs.keyframe_handling import (
    REQUESTED_FRAME, dataset_frame_bounds, holder_frame_socket,
)
from ..handle_blender_structs.node_handling import get_min_gn
from ..handle_blender_structs.units import unit_label_from_value
from ..io.multiscale import (
    Level, ViewBudgetExceeded, plan_dynamic, plan_view,
)
from ..io.volume import NR_HIST_BINS, HISTOGRAM_SAMPLE_SIZE, normalize_volume, ram_import, volume_metadata
from ..ui.preferences import addon_preferences
from . import streams
from .ram_requests import GridRequest, collect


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


def scene_view(scene, window, render_graph=None):
    """Evaluate one world projection for the scene. None means full viewport extent."""
    deps = render_graph if render_graph is not None else bpy.context.evaluated_depsgraph_get()
    culling = addon_preferences().ram_view
    if culling == "CAMERA" or (culling == "AUTO" and render_graph is not None):
        return deps, _camera_projection(scene, deps)
    return deps, _viewport_projection(window) if culling == "AUTO" else None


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


def _clip_key(view):
    return view.clip.tobytes() if view is not None else None


class ChannelStream:
    """A delivery shared only while consumers agree on their view and normalization."""

    requests: list[GridRequest]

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
        if channel.force_remaking_files:
            for level in [self.static_level, *self.levels]:
                level.source["reload"] = True
        self.view = None
        self.visible = True
        self.pending = None
        self.vertex_offset = 0
        self.values = None
        self.nodes = []
        self.requests = []
        self.inputs_dirty = False
        self.metadata_dirty = False
        self.enabled = True  # Before attachment the import selection is authoritative.
        self.key = None
        self.scale_label = None
        self.last_view = None
        self.last_resident = 0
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
        return cls(channel, choices, dynamic)

    def _sampling(self, level):
        # The worker opens each file/path once per registration. Local arrays
        # can only be shared when both plans refer to the same live object.
        data = self.channel.data
        backing = id(level.array) if data.is_anonymous else data.source
        return (backing, data.ix, level.source["path"], level.name, level.axes,
                level.array.dtype.str, tuple(level.layout), level.block_bytes,
                level.step, level.offset, level.source["stride"])

    @property
    def demand(self):
        levels = self.levels if self.mode == "Multiscale" else (self.static_level,)
        return self.requests[0].demand, self.scale, tuple(self._sampling(level) for level in levels)

    @property
    def binding(self) -> str:
        """All split views retain this opening's reference level until replacement."""
        return self.channel.binding_id

    def for_replacement(self):
        """Reuse packed samples by offset without modifying the running stream."""
        staged = copy(self)
        products = {"grid": self.channel.products["grid"].model_copy(deep=True)}
        staged.channel = self.channel.model_copy(update={"products": products})
        staged.nodes = []
        staged.requests = self.requests.copy()
        staged.inputs_dirty = False
        staged.pending = staged.last_view = staged.values = None
        return staged

    def bind(self, requests, attached):
        if self.pending and not {r.instance for r in self.requests}.intersection(r.instance for r in requests):
            self.pending = self.last_view = None
        self.requests = requests
        self.enabled = bool(requests)
        self.visible = self.enabled and requests[0].visible
        self.view = requests[0].view if requests else None
        if requests:
            self.mode = requests[0].mode
        if attached:
            nodes = [r.node for r in requests]
            if nodes != self.nodes:
                self.inputs_dirty = True
            self.nodes = nodes

    def _select(self, mode, view, budget, resident):
        if mode == "Multiscale":
            return plan_dynamic(self.levels, view, budget, resident=resident)
        return plan_view([self.static_level], view, budget, resident=resident)

    def plan(self, view, frame, budget, *, resident=0):
        """Keep pending work when a pan still selects the same blocks."""
        crop = _clip_key(view)
        state = (self.mode, frame, budget, crop) if self.visible else ()
        # A committed view needs no allocation on an idle tick. Recheck the
        # footprint while work is pending or a previous plan could not fit.
        if state == self.last_view and (resident == self.last_resident or (self.key and self.pending is None)):
            return
        self.last_resident = resident
        self.error = None
        plan = None
        if not self.visible:
            self.refine = None
        else:
            try:
                plan = self._select(self.mode, view, budget, resident)
            except ViewBudgetExceeded as exc:
                self.error = str(exc)
        key = (frame, plan.level.name, plan.blocks) if plan else ()
        self.last_view = state
        if self.key == key:
            self.pending = None
        elif (self.pending is None or self.pending[:2] != (key, budget)
              or (plan and self.pending[2].batch_size > plan.batch_size)):
            # Small pans within the same blocks do not invalidate useful work.
            self.pending = (key, budget, plan)
            self.ready_at = time.monotonic() + 0.04 if plan else 0.

    def normalize(self, values):
        if values is None:
            values = np.zeros((1, 1, 1), dtype="f4")
        sample = not bpy.app.background and values.size > HISTOGRAM_SAMPLE_SIZE
        peak, metadata = normalize_volume(values, self.scale, sample=sample)
        return values, peak, metadata, sample

    def apply(self, key, plan, normalized):
        values, self.scale, metadata, sample = normalized
        if plan:
            self.step = plan.level.step
            self.origin = tuple(np.asarray(plan.lo) * self.step + plan.level.offset)
        else:
            self.step = (1., 1., 1.)
            self.origin = (0., 0., 0.)

        if metadata is not None:
            self.channel.products["grid"] = ram_import(self.channel.data, self.mode, metadata)
            self.metadata_dirty = True
        self.values = values.ravel(order="F")
        if metadata and sample and self.scale:
            self.refine = (self.values, -1. if values.min() < 0 else 0.)
        self.shape = values.shape
        self.key = key
        self.next_label = _scale_label(self.channel.data, plan.level) if plan else "culled"
        if plan and "t" in self.channel.data.axes_order:
            self.next_label = f"t={key[0]} · {self.next_label}"

    def apply_inputs(self, nodes=None):
        if nodes is None:
            self.inputs_dirty = False
        for node in self.nodes if nodes is None else nodes:
            if self.metadata_dirty:
                apply_volume_metadata(node, self.channel.products["grid"].metadata)
            node.inputs["Vertex Offset"].default_value = self.vertex_offset
            node.inputs["Grid Origin"].default_value = self.origin
            node.inputs["Voxel Size"].default_value = self.step
            for axis, n in zip("XYZ", self.shape):
                node.inputs["Size " + axis].default_value = n
        self.metadata_dirty = False


def _saved_range(node):
    size = int(np.prod([node.inputs["Size " + axis].default_value for axis in "XYZ"]))
    return node.inputs["Vertex Offset"].default_value, size


def compact_saved(dataset):
    """Release unused ranges on a suspended holder without reopening any sources."""
    holder = dataset.holder.object
    if not holder.get(Holder.PACKED):
        return
    nodes = list(dataset._ram_imports())
    if not nodes:
        dataset.holder.enable_packed_volume_data(False)
    else:
        used = {_saved_range(node) for node in nodes}
        if sum((size + 2) // 3 for _, size in used) < len(holder.data.vertices):
            _pack_samples(holder, (), nodes)


def _pack_samples(holder, channels, offline):
    """Reuse unchanged samples from the mesh. Publish offsets only after the write succeeds."""
    previous = None
    ranges = []
    candidates = {}

    def saved(offset, size, label):
        nonlocal previous
        if previous is None:
            previous = db.named_attribute(holder, "position").reshape(-1)
        start = offset * 3
        if start < 0 or start + size > previous.size:
            raise ValueError(f"Invalid saved RAM range for {label!r}")
        return previous[start:start + size]

    def assign(key, values):
        # Independent reads can have the same request key but different final bytes.
        matches = candidates.setdefault(key, [])
        for i in matches:
            other = ranges[i]
            if (values.ctypes.data == other.ctypes.data
                    or memoryview(values).cast("B") == memoryview(other).cast("B")):
                return i
        matches.append(len(ranges))
        ranges.append(values)
        return len(ranges) - 1

    live = []
    for channel in channels:
        data = channel.channel.data
        source = id(channel.static_level.array) if data.is_anonymous else data.source
        key = (source, data.ix, channel.key, channel.shape, channel.scale)
        values = channel.values
        if values is None:
            values = saved(channel.vertex_offset, int(np.prod(channel.shape)), channel.channel.name)
        live.append(assign(key, values))

    frozen = []
    for node in offline:
        offset, size = _saved_range(node)
        index = assign((offset, size), saved(offset, size, node.label))
        frozen.append((node.inputs["Vertex Offset"], index))

    offsets = Holder.pack_volume_data(holder, ranges)
    for channel, index in zip(channels, live):
        channel.vertex_offset = offsets[index]
    for socket, index in frozen:
        socket.default_value = offsets[index]


def recover_channels(nodes, previous, *, retry=False):
    """Retain live deliveries and reopen each other applied RAM binding independently."""
    from ..importing.preparation import SourceImport
    from ..models import SourceModel
    from .sources import binding_id, graph_key

    bindings = {binding_id(node): node for node in nodes}
    channels = []
    missing = {}
    if previous is not None:
        channels = [c.for_replacement() for c in previous.channels if c.binding in bindings]
        for channel in channels:
            bindings.pop(channel.binding, None)
        if not retry:
            missing = {key: error for key, error in previous.unavailable.items() if key in bindings}

    options = {}
    for key, node in bindings.items():
        if key in missing:
            continue
        path = node.label or node.name
        try:
            settings = applied_settings(node)
            path = settings.path
            if path.startswith("array://"):
                raise ValueError("The original array is unavailable. Supply a replacement source.")
            data = SourceModel.from_file(bpy.path.abspath(path), channel=settings.channel,
                                         resolution=reference_level(node), axes_order=node.get("_MiN_axes"))
            item = SourceImport.plan(data, slot=int(graph_key(node)[5:]), name=node.label)
            item.binding_id = key
            channels.append(ChannelStream.from_source(item, settings.resolution == "dynamic", options))
        except Exception as exc:
            missing[key] = (path, f"{node.label or node.name}: {exc}")
    return channels, missing


class StreamingDataset:
    def __init__(self, context, model=None, *, retained=(), origin=None):
        self.scene, self.window = context.scene, context.window
        self.scene_uid = None
        self.holder_uid = None
        self._staging_holder = None
        self._pending_imports = {}
        self._recipes = ()
        self.slice_cube = None
        self.dataset_origin = model.dataset_origin_world if origin is None else origin
        self.registration = next(streams.registrations)
        self.unavailable = {}
        self.reader = streams.pool.reader
        self.retrying_read = False
        self.last_budget = None
        self.resident_per_view = 0
        self.fast_until = 0.
        self.channels = list(retained)
        self.repack = False
        if model is not None:
            options_by_source: dict[tuple[str, str], list] = {}
            for ch in model.channels:
                if not ch.in_ram:
                    continue
                if "label_mesh" in ch.products:
                    raise ValueError("In RAM supports volumes and surfaces. Deselect label masks.")
                if "grid" in ch.products:
                    self.channels.append(ChannelStream.from_source(ch, model.dynamic_scale, options_by_source))
        if not self.channels:
            raise ValueError("Enable a volume or surface for In RAM")

    def begin_load(self, holder, model, *, interactive=True, pending_imports=(), recipes=(), append=False):
        """Plan without changing an existing holder or creating a placeholder."""
        # A blank Dataset already has a holder, but its transform and frame
        # input are placeholders until the first batch is applied.
        self.holder = holder
        self.frame_start, self.frame_end = dataset_frame_bounds(model, holder if append else None)
        self._staging_holder = holder if append else None
        self._pending_imports = dict(pending_imports)
        # Preserve a scripted scale choice even when Include defers the first read.
        modes = {key: scale_mode(n) for n, key in self._pending_imports.items()
                 if "Scale Mode" in n.inputs and n.get("_MiN_unloaded") and n.inputs["original_path"].default_value}
        for channel in self.channels:
            if channel.binding in modes:
                channel.mode = modes[channel.binding]
        self._recipes = recipes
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

    def cancel_load(self):
        streams.pool.release(self)
        if streams.pool.limits:
            # Drop any partial cache for this unregistered stream.
            self.reader.configure(streams.pool.limits)
        else:
            streams.pool.close()

    def attach(self, dataset, *, resume=False):
        self._staging_holder = None
        self._pending_imports.clear()
        self._recipes = ()
        self.scene_uid = self.scene.session_uid
        self.holder_uid = self.holder.session_uid
        self.needs_rebind = False
        self._bind_nodes(dataset)
        # Reopening starts from the saved sockets. Write offsets only after
        # the first complete frame has replaced the saved samples.
        if not resume:
            for channel in self.channels:
                channel.apply_inputs()
        streams.register(self)
        self.holder["_MiN_stream_id"] = self.registration

    def _bind_nodes(self, dataset):
        cube = dataset.slicecube
        self.slice_cube = cube.object if cube else None
        self.sync_imports()

    def _snapshot(self, render_graph=None, projection=None):
        deps, world_clip = projection or scene_view(self.scene, self.window, render_graph)
        placement, clips = self._view_context(deps, world_clip)
        attached = self.holder_uid is not None
        return collect(
            self.channels, holder=self.holder if attached else self._staging_holder,
            deps=deps, render=render_graph is not None, placement=placement, clips=clips,
            offset=self.frame_offset, origin=self.dataset_origin,
            pending=self._pending_imports, recipes=self._recipes,
        )

    def sync_imports(self, render_graph=None, *, projection=None):
        """Discover consumers without writing to the graph or starting any reads."""
        requests = self._snapshot(render_graph, projection)
        bindings: dict[str, list] = {}
        for channel in self.channels:
            bindings.setdefault(channel.binding, []).append(channel)
        deliveries = []
        for binding, siblings in bindings.items():
            if self.holder_uid is not None and binding not in requests:
                self.repack = True
                continue
            groups = self._deliveries(siblings, requests.get(binding, []))
            if len(groups) < len(siblings):
                self.repack = True
            deliveries.extend(groups)
        self.channels = deliveries

    def _deliveries(self, siblings, requests):
        """Keep a resident range when splitting, and reuse it when views converge."""
        if not requests:
            siblings[0].bind([], self.holder_uid is not None)
            return siblings[:1]
        previous = {r.instance: c for c in siblings for r in c.requests}
        groups: dict[tuple, list[GridRequest]] = {}
        for request in requests:
            prior = previous.get(request.instance)
            peak = (prior or siblings[0]).scale
            # A hidden import can rejoin after its former range has been freed.
            # Its first signal peak lives on the Blender instance.
            if prior is None and request.node is not None and self.holder_uid is not None:
                maximum = request.node.inputs["Original Maximum"].default_value
                if maximum != 1. or peak is not None:
                    peak = maximum or None
            groups.setdefault((request.demand, peak), []).append(request)

        # Assign unchanged views first, even if a moved node comes first in Blender.
        available = {(c.requests[0].demand, c.scale): c for c in siblings if c.requests}
        assigned = {key: available[key] for key in groups if key in available}
        unused = [c for c in siblings if c not in assigned.values()]
        deliveries = []
        for key, group in groups.items():
            channel = assigned.get(key)
            if channel is None:
                prior = previous.get(group[0].instance)
                if prior is not None and prior in unused:
                    channel = prior
                    unused.remove(prior)
                elif prior is None and unused:
                    channel = unused.pop(0)
                else:
                    # Only the source descriptor and immutable levels are shared.
                    original = prior or siblings[0]
                    channel = original.for_replacement()
                    channel.refine = None
            assert channel is not None
            if channel.scale != key[1]:
                channel.scale = key[1]
                channel.key = channel.last_view = channel.refine = None
            channel.bind(group, self.holder_uid is not None)
            deliveries.append(channel)
        return deliveries

    def _current(self, render_graph, projection):
        """Reject a late result if Blender changed since these requests were planned."""
        if self.scene_uid is None:
            return True
        if self.needs_rebind or streams.stream_for_holder(self.holder) is not self:
            return False
        current = self._snapshot(render_graph, projection)
        expected = {(c.binding, r.instance, r.demand) for c in self.channels for r in c.requests}
        return expected == {(binding, r.instance, r.demand) for binding, group in current.items() for r in group}

    def rebind(self):
        """Undo can replace every RNA reference, including the import nodes."""
        from .dataset import Dataset

        scene = next((s for s in bpy.data.scenes if s.session_uid == self.scene_uid), None)
        if scene is None:
            return False
        holder = next((o for o in scene.objects if o.session_uid == self.holder_uid), None)
        if holder is None or holder.get("_MiN_stream_id") != self.registration:
            return False
        self.scene, self.holder, self.window = scene, holder, bpy.context.window
        cube = Dataset._from_scene(scene, holder).slicecube
        self.slice_cube = cube.object if cube else None
        # The restored mesh and offsets may belong to a different view.
        for channel in self.channels:
            channel.nodes = []
            channel.requests = []
            channel.pending = channel.last_view = channel.key = None
            channel.refine = channel.values = channel.scale_label = None
            channel.scale = channel.error = None
        self.needs_rebind = False
        return True

    def offline_nodes(self):
        from .dataset import Dataset
        from .sources import binding_id
        for node in Dataset._from_scene(self.scene, self.holder)._ram_imports():
            if binding_id(node) in self.unavailable:
                yield node

    def store_volume_data(self):
        if not self.repack and not any(channel.values is not None for channel in self.channels):
            return
        _pack_samples(self.holder, self.channels, self.offline_nodes() if self.unavailable else ())
        self.repack = False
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
        if pool.owner is self and self.reader.active is not channel:
            pool.release(self)  # The consumer of a running histogram disappeared.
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
        from ..blender_objects import recipes
        from .dataset import Dataset
        for obj in Dataset._from_scene(self.scene, self.holder).objects.values():
            recipes.refresh_histogram(obj, ch, channel.nodes)

    def _pending_groups(self):
        """Share a dense output only for the same sampling and normalization."""
        groups: dict[tuple, list[ChannelStream]] = {}
        for channel in self.channels:
            if channel.pending is None:
                continue
            key, _, plan = channel.pending
            if plan is None:
                groups[(channel,)] = [channel]
            else:
                sample = (channel._sampling(plan.level), key, plan.lo, plan.hi, channel.scale)
                groups.setdefault(sample, []).append(channel)
        return groups.values()

    def _batch(self):
        # One waiter per dense output, including clears that need no I/O.
        batch = [(group[0], group[0].pending) for group in self._pending_groups()]
        reads = [(plan, key[0], budget // 4)
                 for stream, (key, budget, plan) in batch
                 if plan is not None and not stream.channel.data.is_anonymous]
        return batch, reads

    def _apply_batch(self, batch, results, render_graph, projection):
        volumes = iter(results)
        # Finish local reads before committing any part of a mixed batch.
        staged = []
        for group, (stream, (key, _, plan)) in zip(self._pending_groups(), batch, strict=True):
            if plan is None:
                values = None
            elif stream.channel.data.is_anonymous:
                values = streams.pool.local_result(self, stream, plan)
            else:
                values = next(volumes)
            staged.append((group, key, plan, values))
        if staged and not self._current(render_graph, projection):
            for channel in self.channels:
                if channel.pending is not None:
                    channel.pending = channel.last_view = None
            return False

        # Normalize once, then fan out the finished samples to the actual nodes.
        prepared = [(group, key, plan, group[0].normalize(values))
                    for group, key, plan, values in staged]
        for group, key, plan, normalized in prepared:
            for stream in group:
                stream.apply(key, plan, normalized)
                stream.pending = None
        return True

    def loading_status(self):
        scale = streams._loaded_scale(self.channels)
        for channel in self.channels:
            if channel.pending and channel.pending[0] and "t" in channel.channel.data.axes_order:
                requested = channel.pending[0][0]
                return f"Loading t={requested} · Showing {scale}" if scale else f"Loading t={requested}"
        return f"Loading… {scale}".rstrip()

    def _read_now(self, render_graph, projection):
        """Renders and background imports must finish before Blender continues."""
        pool = streams.pool
        batch, reads = self._batch()
        pool.queue(self, batch, reads)
        try:
            results = pool.read_sync(self, reads) if reads else []
            return self._apply_batch(batch, results, render_graph, projection)
        finally:
            pool.release(self)

    def resident_bytes(self):
        """Actual packed positions and arrays retained across a refresh."""
        packed = len(self.holder.data.vertices) * 12 if self.holder is not None else 0
        # A deferred histogram can retain the same array as a staged result.
        arrays: dict[int, int] = {}
        ticket = streams.pool.tickets.get(self)
        if ticket:
            arrays.update((id(a), a.nbytes) for a in ticket.local.values())
            if isinstance(ticket.result, list):
                arrays.update((id(a), a.nbytes) for a in ticket.result)
        for channel in self.channels:
            if channel.values is not None:
                arrays[id(channel.values)] = channel.values.nbytes
            if channel.refine is not None:
                values = channel.refine[0]
                arrays[id(values)] = values.nbytes
        return packed + sum(arrays.values())

    def refresh(self, *, interactive=True, budget=None, render_graph=None, defer=False):
        projection = None
        if budget is None:
            projection = scene_view(self.scene, self.window, render_graph)
            self.prepare_view(render_graph, projection=projection)
            budget = streams.budget_for(self)
        self.last_budget = budget
        for channel in self.channels:
            previous_view = channel.last_view
            frame = channel.requests[0].frame if channel.requests else None
            channel.plan(channel.view, frame, budget, resident=self.resident_per_view)
            if previous_view != channel.last_view:
                self.fast_until = time.monotonic() + .5
        return defer or self.pump(interactive=interactive, render_graph=render_graph, projection=projection)

    def pump(self, *, interactive=True, render_graph=None, projection=None):
        """Stage a complete batch. Only attached streams can update the holder."""
        if interactive:
            if not self._poll_reads(render_graph, projection):
                return False
        elif not self._read_now(render_graph, projection):
            return False
        if self.holder_uid is not None:
            self.store_volume_data()
            for channel in self.channels:
                # A new consumer can join a resident range without another read.
                if channel.inputs_dirty and channel.key is not None:
                    channel.apply_inputs()
        elif interactive:
            # Recheck the final placement and animation when the holder is attached.
            self.last_budget = None
        return True

    def _poll_reads(self, render_graph, projection):
        pool = streams.pool
        pool.tick()
        batch, reads = self._batch()
        pool.queue(self, batch, reads)
        if not batch:
            self.retrying_read = False
            self.refine_histogram()
            return True
        try:
            results = pool.poll(self) if reads else []
            if results is None:
                return False
            applied = self._apply_batch(batch, results, render_graph, projection)
        except ConnectionError:
            pool.release(self)
            if self.retrying_read:
                self.retrying_read = False
                raise
            self.retrying_read = True
            return False
        except Exception:
            pool.release(self)
            raise
        pool.release(self)
        self.retrying_read = False
        return applied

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

    def prepare_view(self, render_graph=None, *, projection=None) -> None:
        """Determine visibility before dividing RAM or choosing a resolution."""
        self.sync_imports(render_graph, projection=projection)
        if self.unavailable and self.holder_uid is not None:
            from .sources import binding_id
            live = {binding_id(node) for node in self.offline_nodes()}
            if live != self.unavailable.keys():
                self.unavailable = {key: self.unavailable[key] for key in live}
                self.repack = True

    def _view_context(self, deps, projection):
        """Evaluate timing and scene clip matrices once per holder."""
        prefs = addon_preferences()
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
        clips = [] if projection is None else [projection]
        if prefs.ram_slice_cube:
            cube = self._world_to_cube(deps)
            if cube is not None:
                clips.append(cube)

        return placement, clips
