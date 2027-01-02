"""Live, session-only streams for microscopy grids and label meshes."""
from copy import copy
import time

import bpy
import numpy as np
from mathutils import Matrix

from ..objects.holder import Holder
from ..nodes.geometry.builders import apply_volume_metadata
from ..nodes.geometry.utilities._import_access import applied_settings, reference_level, scale_mode
from ..io.metadata import read_source_options
from ..blender.keyframes import (
    REQUESTED_FRAME, dataset_frame_bounds, holder_frame_socket,
)
from ..blender.modifiers import get_min_gn
from ..models.units import unit_label_from_value
from .multiscale import (
    Level, ViewBudgetExceeded, plan_dynamic, plan_preview, plan_refinement, plan_view,
)
from ..io.cache.artifacts import ChannelImportModel
from ..io.histogram import HISTOGRAM_SAMPLE_SIZE, NR_HIST_BINS, normalize_volume, volume_metadata
from ..ui.preferences import addon_preferences
from ..io.mesh_safety import MeshCancelled
from . import handlers
from .packing import pack_samples
from .grid_requests import StreamRequest, collect
from .viewport import scene_view


def ram_import(data, mode, metadata):
    return ChannelImportModel(constructors=[{
        "Source": "In RAM", "Scale Mode": mode, "scale": data.dataset_resolution,
        "channel_ix": data.ix, "original_path": data.source,
    }], metadata=metadata)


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

    requests: list[StreamRequest]

    def __init__(self, channel, options, dynamic, product="grid"):
        self.channel = channel
        self.product = product
        self.rejected = set()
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
        # Navigation shares staging with initial previews but keeps the calibrated peak.
        self.navigation_until = 0.
        self.preview = False
        self.staged_result = None
        self.vertex_offset = self.mesh_slot = 0
        self.step = (1.,)*3
        self.origin = (0.,)*3
        self.values = None
        self.nodes = []
        self.requests = []
        self.inputs_dirty = False
        self.metadata_dirty = False
        self.enabled = True  # Before attachment the import selection is authoritative.
        self.key = None
        self.scale_label = None
        self.last_view = None
        self.scale = None
        self.refine = None
        self.error = None

    @classmethod
    def from_source(cls, channel, dynamic, options_by_source, product="grid"):
        """Resolve this channel's levels, sharing discovery only within one source."""
        data = channel.data
        key = (data.source, data.source_axes_order or data.axes_order)
        choices = (data,) if data.is_anonymous else data._source_levels
        if not choices:
            if key not in options_by_source:
                options_by_source[key] = read_source_options(data.source, addon_preferences(), axes_order=key[1])
            choices = [option.sources[data.ix] for option in options_by_source[key]]
        return cls(channel, choices, dynamic, product)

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
        # Products, normalization and mesher settings affect outputs only.
        return self.requests[0].sampling, tuple(self._sampling(level) for level in levels)

    @property
    def binding(self) -> str:
        """All split views retain this opening's reference level until replacement."""
        return self.channel.binding_id

    @property
    def delivery(self):
        return self.binding, self.product

    def for_replacement(self):
        """Reuse packed samples by offset without modifying the running stream."""
        staged = copy(self)
        staged.rejected = set()
        products = {self.product: self.channel.products[self.product].model_copy(deep=True)}
        staged.channel = self.channel.model_copy(update={"products": products})
        staged.nodes = []
        staged.requests = self.requests.copy()
        staged.inputs_dirty = False
        staged.pending = staged.last_view = staged.values = staged.staged_result = None
        staged.scale = self.normalization_peak
        staged.navigation_until = 0.
        staged.preview = False
        return staged

    def bind(self, requests, attached):
        if (self.pending or self.staged_result) and not {r.instance for r in self.requests}.intersection(
                r.instance for r in requests):
            self.pending = self.last_view = self.staged_result = None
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
        self.requests = requests

    def _select(self, mode, view, budget):
        select = plan_dynamic if mode == "Multiscale" else plan_view
        levels = self.levels if mode == "Multiscale" else [self.static_level]
        return select(levels, view, budget, rejected=self.rejected)

    @property
    def staging(self):
        return self.preview or bool(self.navigation_until)

    def _navigation_plan(self, target, view, budget, *, new_frame):
        """Preview the new timepoint within its crop, or keep coverage across a pan."""
        if not new_frame and (target.level.name, target.blocks) == self.key[1:3]:
            return target
        # Only pans use a stable full overview. Scrubbing respects the current
        # frustum and slice, even when the previous frame covered the same blocks.
        overview = plan_preview(self.levels, view if new_frame else None, budget,
                                target=target, rejected=self.rejected)
        if overview is None:
            return target
        if self.preview:
            # Scrubbing during initial refinement must not lock in a coarse peak.
            overview.intermediate = True
            return overview
        self.navigation_until = time.monotonic() + .15
        if new_frame:
            return overview
        # A resident crop can still cover the new view, even at another scale.
        level = next((level for level in self.levels if level.name == self.key[1]), None)
        if level is not None and level.step == self.step:
            try:
                visible = target if level is target.level else plan_view([level], view, budget)
            except ViewBudgetExceeded:
                return overview
            if visible and set(visible.blocks).issubset(self.key[2]):
                return None  # Hold the current geometry until the view settles.
        return overview

    def reject_mesh(self, pending):
        """Handle a mesh complexity refusal only for the still-current generation."""
        if pending is not self.pending or self.product != "label_mesh":
            return
        key, budget, plan = pending
        self.rejected.add((plan.level.name, plan.level.stride))
        if plan.intermediate:
            # Stop refining this mesh at its last safe level for the current view.
            for level in self.levels:
                if level is plan.level:
                    break
                self.rejected.add((level.name, level.stride))
        self.pending = None
        initial = self.preview and self.key is None
        self.plan(self.view, key[0], budget, retry=True, preview=initial, progressive=initial)
        if self.pending is None and not self.error and self.scale_label:
            self.scale_label = f"{self.next_label} · mesh safety limit"

    def plan(self, view, frame, budget, *, retry=False, preview=False, progressive=False):
        """Keep pending work when a pan still selects the same blocks."""
        crop = _clip_key(view)
        mesh = self.requests[0].mesh if self.visible and self.product == "label_mesh" else None
        state = (self.mode, frame, budget, mesh, crop) if self.visible else ()
        previous = self.last_view
        pan = (crop and previous and previous != state and previous[:-1] == state[:-1])
        if state != previous:
            self.rejected.clear()
        elif not retry:
            # Finish an in-flight overview before refining a stationary view.
            if not self.navigation_until:
                return
            if progressive and (self.pending or self.staged_result or time.monotonic() < self.navigation_until):
                return
        self.navigation_until = 0.
        self.error = None
        if preview:
            self.preview = False
        plan = None
        if not self.visible:
            self.refine = None
        else:
            try:
                plan = self._select(self.mode, view, budget)
                if progressive and self.mode == "Multiscale" and plan:
                    new_frame = bool(self.key and self.key[0] != frame)
                    if preview:
                        overview = plan_preview(self.levels, view, budget, target=plan, rejected=self.rejected)
                        if overview is not None:
                            plan = overview
                            self.preview = True
                    elif self.preview and not new_frame:
                        plan = plan_refinement(self.levels, view, budget, resident_step=self.step,
                                               target=plan, rejected=self.rejected)
                    elif new_frame or (pan and self.key and not addon_preferences().ram_slice_cube):
                        plan = self._navigation_plan(plan, view, budget, new_frame=new_frame)
                        if plan is None:
                            self.pending = self.staged_result = None
                            self.last_view = state
                            return
            except ViewBudgetExceeded as exc:
                self.error = ("Label mesh too complex. Choose a coarser scale or narrow the view."
                              if self.rejected else str(exc))
                if mesh:
                    # No clear on overflow. Keep the last complete mesh visible.
                    self.pending = None
                    self.last_view = state
                    return
        # Undo and offline reopening can restore a coarse preview. When the
        # first delivery is finer, establish its peak from the new samples.
        if self.key is None and self.nodes and self.product == "grid" and plan:
            saved_step = self.nodes[0].inputs["Voxel Size"].default_value
            if np.prod(plan.level.step) < np.prod(saved_step) and not np.allclose(plan.level.step, saved_step):
                self.scale = None
        key = (frame, plan.level.name, plan.blocks) if plan else ()
        if mesh and plan:
            key += (plan.level.stride, plan.lo, plan.hi, mesh)
        self.last_view = state
        # A view change can promote the in-flight level to the final target
        # without changing any blocks. Reuse its transfer and update its role.
        current = self.staged_result[0] if self.staged_result else self.pending
        if current and current[:2] == (key, budget):
            if plan is not None:
                current[2].intermediate = plan.intermediate
            return
        self.staged_result = None
        if self.key == key:
            self.pending = None
        else:
            self.pending = (key, budget, plan)
            self.ready_at = time.monotonic() + 0.04 if plan else 0.

    @property
    def normalization_peak(self):
        # The overview can miss the brightest voxel or even the entire signal.
        return None if self.preview else self.scale

    def normalize(self, values):
        if values is None:
            values = np.zeros((1, 1, 1), dtype="f4")
            if self.preview and self.key:
                # A hidden or culled delivery supplies no new calibration.
                return values, self.scale, None, False
        sample = not bpy.app.background and values.size > HISTOGRAM_SAMPLE_SIZE
        peak, metadata = normalize_volume(values, self.normalization_peak, sample=sample)
        return values, peak, metadata, sample

    def apply(self, key, plan, normalized):
        values, self.scale, metadata, sample = normalized
        self.set_selection(key, plan)

        if metadata is not None:
            self.channel.products["grid"] = ram_import(self.channel.data, self.mode, metadata)
            self.metadata_dirty = True
        self.values = values.ravel(order="F")
        if metadata and sample and self.scale and not self.preview:
            self.refine = (self.values, -1. if values.min() < 0 else 0.)
        self.shape = values.shape

    def set_selection(self, key, plan):
        if plan:
            self.step = plan.level.step
            self.origin = tuple(np.asarray(plan.lo) * self.step + plan.level.offset)
        else:
            self.step = (1., 1., 1.)
            self.origin = (0., 0., 0.)

        self.key = key
        self.next_label = self.selection_label(key, plan)

    def selection_label(self, key, plan):
        if plan is None:
            return "culled"
        label = _scale_label(self.channel.data, plan.level)
        return f"t={key[0]} · {label}" if "t" in self.channel.data.axes_order else label

    def loading_status(self, *, initial=False, interrupted=False):
        """Describe the packed result separately from work awaiting a holder update."""
        shown = self.scale_label
        if not self.enabled:
            return "Excluded"
        if self.error:
            return f"Showing · {shown}" if shown else "Load failed"

        request = self.staged_result[0] if self.staged_result else self.pending
        if request and request[2] is not None:
            key, _, plan = request
            preview = plan.intermediate or self.navigation_until or (initial and self.preview)
            kind = "preview" if preview else "target"
            action = f"Loading {kind} · {self.selection_label(key, plan)}"
        elif self.values is not None:
            kind = "preview" if self.preview else "target"
            action = f"Preparing {kind} · {self.next_label}"
        elif initial:
            return ""  # Unchanged input retained during an append or replacement.
        elif request:
            action = "Culling…"
        elif self.staging:
            action = "Refinement pending"
        elif shown:
            if shown == "culled":
                return "Culled"
            return f"Showing · {shown}" if interrupted else f"Final · {shown}"
        else:
            return ""

        if not shown or initial:
            return action
        label = "Showing preview" if self.preview else "Showing"
        return f"{label} · {shown}\n{action}"

    def apply_inputs(self, nodes=None):
        if nodes is None:
            self.inputs_dirty = False
        for node in self.nodes if nodes is None else nodes:
            if self.product == "label_mesh":
                node.inputs["Mesh Slot"].default_value = self.mesh_slot
                node.inputs["Grid Origin"].default_value = self.origin
                node.inputs["Voxel Size"].default_value = self.step
                continue
            if self.metadata_dirty:
                apply_volume_metadata(node, self.channel.products["grid"].metadata)
            node.inputs["Vertex Offset"].default_value = self.vertex_offset
            node.inputs["Grid Origin"].default_value = self.origin
            node.inputs["Voxel Size"].default_value = self.step
            for axis, n in zip("XYZ", self.shape):
                node.inputs["Size " + axis].default_value = n
        self.metadata_dirty = False


def recover_channels(nodes, previous, *, retry=False):
    """Retain live deliveries and reopen each other applied RAM binding independently."""
    from ..importing.preparation import SourceImport
    from ..models import SourceModel
    from ..objects.sources import binding_id, graph_key

    bindings = {(binding_id(node), "grid" if "Grid" in node.outputs else "label_mesh"): node for node in nodes}
    channels = []
    missing = {}
    if previous is not None:
        channels = [c.for_replacement() for c in previous.channels if c.delivery in bindings]
        for channel in channels:
            bindings.pop(channel.delivery, None)
        if not retry:
            missing = {key: previous.unavailable[key] for key, _ in bindings if key in previous.unavailable}

    options = {}
    for (key, product), node in bindings.items():
        if key in missing:
            continue
        path = node.label or node.name
        try:
            if product == "label_mesh" and "Mesh Slot" not in node.inputs:
                raise ValueError("Reload the labelmask data to use holder storage.")
            settings = applied_settings(node)
            path = settings.path
            if path.startswith("array://"):
                raise ValueError("The original array is unavailable. Supply a replacement source.")
            data = SourceModel.from_file(bpy.path.abspath(path), channel=settings.channel,
                                         resolution=reference_level(node), axes_order=node.get("_MiN_axes"))
            item = SourceImport.plan(data, slot=int(graph_key(node)[5:]), name=node.label,
                                     grid=product == "grid", mesh_resolution=settings.mesh_resolution,
                                     mesher=settings.mesher, **settings.mesh_parameters)
            item.binding_id = key
            channels.append(ChannelStream.from_source(item, settings.resolution == "dynamic", options, product))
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
        self._preview_load = False
        self.slice_cube = None
        self.dataset_origin = model.dataset_origin_world if origin is None else origin
        self.registration = next(handlers.registrations)
        self.unavailable = {}
        self.reader = handlers.pool.reader
        self.retrying_read = False
        self.last_budget = None
        self.fast_until = 0.
        self.channels = list(retained)
        self.repack = False
        if model is not None:
            options_by_source: dict[tuple[str, str], list] = {}
            for ch in model.channels:
                if not ch.in_ram:
                    continue
                for product in ch.products:
                    self.channels.append(ChannelStream.from_source(ch, model.dynamic_scale, options_by_source, product))
        if not self.channels:
            raise ValueError("Enable a volume, surface or label mask for In RAM")

    def begin_load(self, holder, model, *, interactive=True, pending_imports=(), recipes=(), append=False,
                   preview=False):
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
        self._preview_load = preview
        if holder is None or (append and Holder.DATASET_INPUT_SCALE not in holder):
            self.holder = None
            from ..scene import Scene
            scene = Scene(self.scene)
            scene._resolve_auto_import_scale(model)
            scale, offset = scene.scene_model.import_placement(
                model.channels[0].data.unit, model.intermediate_bbox)
            self.placement = Matrix.Scale(scale, 4)
            self.placement.translation = offset
        return self.refresh(interactive=interactive)

    def cancel_load(self):
        handlers.pool.release(self)
        if handlers.pool.limits:
            # Drop any partial cache for this unregistered stream.
            self.reader.configure(handlers.pool.limits)
        else:
            handlers.pool.close()

    def attach(self, dataset, *, resume=False):
        self._staging_holder = None
        self._pending_imports.clear()
        self._recipes = ()
        self.scene_uid = self.scene.session_uid
        self.holder_uid = self.holder.session_uid
        self.needs_rebind = False
        self._preview_load = False
        self._bind_nodes(dataset)
        # Reopening starts from the saved sockets. Write offsets only after
        # the first complete frame has replaced the saved samples.
        if not resume:
            for channel in self.channels:
                channel.apply_inputs()
                if channel.preview:
                    # Even an unchanged view must now select its normal target.
                    channel.last_view = None
        handlers.register(self)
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
        bindings: dict[tuple, list] = {}
        for channel in self.channels:
            bindings.setdefault(channel.delivery, []).append(channel)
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
        groups: dict[tuple, list[StreamRequest]] = {}
        for request in requests:
            prior = previous.get(request.instance)
            peak = (prior or siblings[0]).scale
            # A hidden import can rejoin after its former range has been freed.
            # Its first signal peak lives on the Blender instance.
            if request.mesh is None and prior is None and request.node is not None and self.holder_uid is not None:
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
                    channel.preview = original.preview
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
        if self.needs_rebind or handlers.stream_for_holder(self.holder) is not self:
            return False
        current = self._snapshot(render_graph, projection)
        expected = {(c.delivery, r.instance, r.demand) for c in self.channels for r in c.requests}
        return expected == {(binding, r.instance, r.demand) for binding, group in current.items() for r in group}

    def rebind(self):
        """Undo can replace every RNA reference, including the import nodes."""
        from ..dataset import Dataset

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
            channel.scale = channel.error = channel.staged_result = None
            channel.preview = False
        self.needs_rebind = False
        return True

    def offline_nodes(self):
        from ..dataset import Dataset
        from ..objects.sources import binding_id
        for node in Dataset._from_scene(self.scene, self.holder)._ram_imports():
            if binding_id(node) in self.unavailable:
                yield node

    def store_volume_data(self):
        if not self.repack and not any(c.values is not None for c in self.channels):
            return
        offline = self.offline_nodes() if self.unavailable else ()
        pack_samples(self.holder, self.channels, offline)
        self.repack = False
        if REQUESTED_FRAME in self.holder:
            _, frame = holder_frame_socket(self.holder)
            if frame.value != self.frame_offset:
                frame.value = self.frame_offset
        for channel in self.channels:
            # A staged replacement binds its consumers only during attach().
            if channel.nodes:
                if channel.metadata_dirty:
                    self._refresh_histogram(channel)
                channel.apply_inputs()
            if channel.values is not None:
                if channel.product == "grid" and channel.key:  # A cleared grid can still have a budget error.
                    channel.error = None
                channel.scale_label = channel.next_label
                channel.values = None

    def refine_histogram(self):
        # Run at lower priority than visible reads. No network access.
        pool = handlers.pool
        channel = next((c for c in self.channels if c.refine is not None), None)
        if pool.owner is self and self.reader.active is not channel:
            pool.release_grid(self)  # The consumer of a running histogram disappeared.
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
        pool.release_grid(self)
        channel.refine = None
        meta = volume_metadata(hist, lower, 1., channel.scale)
        channel.channel.products["grid"].metadata = meta
        for node in channel.nodes:
            apply_volume_metadata(node, meta)
        self._refresh_histogram(channel)

    def _refresh_histogram(self, channel):
        """Refresh only the data display. Blender owns ramps and thresholds after creation."""
        from ..importing import recipes
        from ..dataset import Dataset
        for obj in Dataset._from_scene(self.scene, self.holder).objects.values():
            recipes.refresh_histogram(obj, channel.channel, channel.nodes)

    def _pending_groups(self, product="grid"):
        """Share a dense output only for the same sampling and normalization."""
        groups: dict[tuple, list[ChannelStream]] = {}
        for channel in self.channels:
            if channel.product != product or channel.pending is None:
                continue
            key, _, plan = channel.pending
            if plan is None:
                groups[(channel,)] = [channel]
            else:
                sample = (channel._sampling(plan.level), key, plan.lo, plan.hi, channel.normalization_peak)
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
                values = handlers.pool.local_result(self, stream, plan)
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
                if stream.staging and self.holder_uid is not None and plan is not None:
                    stream.staged_result = (stream.pending, normalized)
                else:
                    stream.apply(key, plan, normalized)
                stream.pending = None
        return True

    def loading_status(self, channel=None):
        # A failed sibling can prevent an entire staged batch from committing.
        interrupted = any(c.error for c in self.channels)
        initial = self.holder_uid is None
        if channel is not None:
            return channel.loading_status(initial=initial, interrupted=interrupted)
        return handlers._channel_lines(self.channels, initial=initial, interrupted=interrupted)

    def _read_now(self, render_graph, projection):
        """Renders and background imports must finish before Blender continues."""
        pool = handlers.pool
        batch, reads = self._batch()
        pool.queue(self, batch, reads)
        try:
            results = pool.read_sync(self, reads) if reads else []
            return self._apply_batch(batch, results, render_graph, projection)
        finally:
            pool.release_grid(self)

    def refresh(self, *, interactive=True, budget=None, render_graph=None, defer=False):
        projection = None
        if budget is None:
            projection = scene_view(self.scene, self.window, render_graph)
            self.prepare_view(render_graph, projection=projection)
            budget = handlers.budget_for(self)
        self.last_budget = budget
        progressive = (interactive and render_graph is None
                       and addon_preferences().ram_loading == "PROGRESSIVE")
        for channel in self.channels:
            previous_view = channel.last_view
            frame = channel.requests[0].frame if channel.requests else None
            channel.plan(channel.view, frame, budget, preview=self._preview_load,
                         progressive=progressive, retry=channel.preview and not progressive)
            if previous_view != channel.last_view:
                self.fast_until = time.monotonic() + .5
        if self in handlers.pool.mesh_queue or any(c.product == "label_mesh" for c in self.channels):
            handlers.pool.queue_meshes(self)
        return defer or self.pump(interactive=interactive, render_graph=render_graph, projection=projection)

    def receive_mesh(self, job, result):
        """Stage detached arrays for the next holder update."""
        for channel, pending in job.consumers:
            if channel not in self.channels or channel.pending is not pending:
                continue
            channel.pending = None
            if isinstance(result, MeshCancelled):
                channel.last_view = None
                continue
            if isinstance(result, Exception):
                channel.error = str(result)
                continue
            if channel.staging and self.holder_uid is not None:
                channel.staged_result = (pending, (result, job.label_count))
            else:
                self._apply_mesh(channel, pending, result, job.label_count)

    def _apply_mesh(self, channel, pending, result, label_count):
        key, _, plan = pending
        channel.set_selection(key, plan)
        channel.values = result
        if self.holder_uid is None:
            # Seed the recipe once. A later crop must not change shader ranges.
            channel.channel.products["label_mesh"] = ram_import(
                channel.channel.data, channel.mode, {"max": int(result.oid.max(initial=1))})
        reason = ""
        if channel.rejected:
            reason = " · mesh safety limit"
        elif channel.mode == "Multiscale" and plan.level is not channel.levels[0] and not channel.staging:
            reason = " · streaming data budget"
        unit = "label" if label_count == 1 else "labels"
        channel.next_label = f"{channel.next_label} · {label_count} {unit}{reason}"

    def _finish_previews(self):
        # A grid may finish several ticks before a sibling mesh. Keep the resident
        # offsets, dimensions and keys intact until the whole batch succeeds.
        failed = any(c.error for c in self.channels if c.staging)
        for channel in self.channels:
            if not channel.staging:
                continue
            staged = channel.staged_result
            channel.staged_result = None
            channel.preview = False
            if failed:
                channel.navigation_until = 0.
            if staged is None or failed:
                continue
            pending, result = staged
            key, _, plan = pending
            if plan.intermediate:
                channel.preview = True
                channel.last_view = None  # Recompute from Blender after this holder update.
            if channel.product == "grid":
                channel.apply(key, plan, result)
            else:
                self._apply_mesh(channel, pending, *result)

    def _pump_meshes(self, interactive, render_graph, projection):
        pool = handlers.pool
        while True:
            if not self._current(render_graph, projection):
                pool.release(self)
                return False
            for channel in self.channels:
                if channel.product == "label_mesh" and channel.pending and channel.pending[2] is None:
                    channel.set_selection((), None)
                    channel.scale_label = channel.next_label
                    channel.pending = channel.values = None
                    self.repack = True
                    channel.inputs_dirty = True
                    if self.holder_uid is None:
                        channel.channel.products["label_mesh"] = ram_import(channel.channel.data, channel.mode, {"max": 1})
            pool.queue_meshes(self)
            if not pool.pump_meshes(self, blocking=not interactive):
                return False
            if not any(c.product == "label_mesh" and c.pending for c in self.channels):
                return True
            if interactive:
                return False

    def pump(self, *, interactive=True, render_graph=None, projection=None):
        """Stage a complete batch. Only attached streams can update the holder."""
        if interactive:
            if not self._poll_reads(render_graph, projection):
                return False
        elif not self._read_now(render_graph, projection):
            return False
        if any(c.product == "label_mesh" and c.pending for c in self.channels):
            if not self._pump_meshes(interactive, render_graph, projection):
                return False
        if self.holder_uid is not None:
            if any(c.staging for c in self.channels):
                if not self._current(render_graph, projection) or any(
                        c.preview and c.last_view is None for c in self.channels):
                    return False
                self._finish_previews()
            self.store_volume_data()
            for channel in self.channels:
                # A new consumer can join a resident range without another read.
                if channel.inputs_dirty and channel.key is not None:
                    channel.apply_inputs()
        elif interactive:
            # Recheck the final placement and animation when the holder is attached.
            self.last_budget = None
        return not any(c.navigation_until for c in self.channels)

    def _poll_reads(self, render_graph, projection):
        pool = handlers.pool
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
            pool.release_grid(self)
            if self.retrying_read:
                self.retrying_read = False
                raise
            self.retrying_read = True
            return False
        except Exception:
            pool.release_grid(self)
            raise
        pool.release_grid(self)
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
            from ..objects.sources import binding_id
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
