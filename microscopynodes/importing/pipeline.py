"""Coordinate imports for the GUI and synchronous callers.

DatasetModel describes what to load. prepare_data obtains the inputs that
Blender's import nodes will use. apply_import selects the target and hands
those inputs to Dataset._apply_batch, which builds or updates the live
Blender objects and connects their nodes.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import bpy

from . import reload
from .preparation import ImportBatch, SourceImport
from ..models import ChannelVizModel, DatasetModel, SourceModel
from ..io.cache.artifacts import file_revision
from ..io.cache import generate
from ..io.cache.generate import channel_cache_path, generate_local_files
from ..io.cache.process import LocalFileProcess
from ..io.readers.zarr import check_source_access
from ..nodes.geometry.utilities._import_access import applied_settings, is_bound
from ..dataset import Dataset
from ..scene import set_background_color, set_render_settings
from ..objects.sources import binding_id, graph_key

if TYPE_CHECKING:
    from ..streaming.dataset import StreamingDataset


def _binding(node, source):
    """Job-local guard against applying a late export over a newer Blender edit."""
    # RAM delivery may change the packed offsets and sample dimensions during export.
    keys = {"Source", "Scale Mode", "original_path", "channel_ix", "scale", "resolution", "Mesher",
            "template_str", "cache_dir", "dataset_hash", "masked"}
    inputs = tuple((s.name, s.default_value, s.is_linked) for s in node.inputs
                   if s.name in keys or s.name.startswith("Affine "))
    return (binding_id(node), graph_key(node), node.id_data.session_uid, node.as_pointer(), node.get("_MiN_unloaded"),
            inputs, getattr(node, "requested_settings", None), file_revision(source.data.source))


@dataclass(frozen=True)
class ImportRequest:
    model: ImportBatch
    scene: bpy.types.Scene
    holder: bpy.types.Object | None
    visualization: tuple[ChannelVizModel, ...] = ()
    slice_cube_mode: str = "SHADER"
    update_data: bool = True
    update_settings: bool = False
    overwrite_background_color: bool = False
    overwrite_render_settings: bool = False
    append: bool = False
    # Keep explicit node targets on the main thread in batch order.
    targets: tuple[bpy.types.Node, ...] = ()
    # A delayed replacement must still target the same opening and Blender instance.
    original_bindings: tuple[tuple, ...] = ()
    # Independent inputs are owned by Blender. Hold only job-local references
    # so a modal reload can verify that the same graph is still present.
    independent: tuple[bpy.types.Node, ...] = ()
    registration: int | None = None

    def validate_target(self, context):
        if context.scene != self.scene:
            raise ValueError("The import scene is no longer active")
        if self.holder is not None and not reload.valid_reload_object(self.holder, self.scene):
            raise ValueError("The reload holder is no longer available")


def build_request(
    model: DatasetModel, *, context=None, holder=None, update_data=True, update_settings=True,
    overwrite_background_color=False, overwrite_render_settings=False,
) -> ImportRequest:
    """Freeze caller options and editable fields without copying lazy arrays or reading data."""
    context = context or bpy.context
    if not model.channels:
        raise ValueError("Import requires at least one source channel")
    if holder is None and update_settings and not update_data:
        raise ValueError("A settings-only update requires a reload holder")
    independent: tuple[bpy.types.Node, ...] = ()
    # Snapshot visualization independently. RAM and file workers only
    # receive the data batch, including explicit requested artifacts.
    channels = [ch.model_copy(update={"viz": ChannelVizModel.model_validate(dict(ch.viz))})
                for ch in model.channels]
    config = DatasetModel(**{**dict(model), "channels": channels})
    if update_data and config.dynamic_scale and config.cache_option != "IN_RAM":
        raise ValueError("Dynamic resolution requires IN_RAM storage")
    used: set[int] = set()
    recipe_slots: dict[int, set[int]] = {}
    meshers = {}
    if holder is not None:
        ds = Dataset.from_holder(holder)
        used, recipe_slots, independent = reload.reload_layout(ds)
        if update_data:
            meshers = {graph_key(node): applied_settings(node) for node in reload.dataset_imports(ds)
                       if "Geometry" in node.outputs and is_bound(node)}
        if independent and update_data:
            check_units(ds, config.channels[0].source)
    imports = []
    for name, ch in zip(config.sources, config.channels):
        source = ch.source
        # Reuse the recipe's slot even if another import occupies the file index.
        existing = recipe_slots.get(source.ix)
        if existing:
            slot = min(existing)
            existing.remove(slot)
        else:
            slot = allocate_slot(source, used)
        mesh_options = {}
        if ch.viz.labelmask:
            viz = ch.viz
            previous = meshers.get(f"ch_id{slot}")
            if previous and not viz.surf_resolution and all(
                    value is None for value in (viz.mesher, viz.adaptivity, viz.reduction_factor, viz.max_error)):
                mesh_options = dict(mesher=previous.mesher, mesh_resolution=previous.mesh_resolution,
                                    **previous.mesh_parameters)
            else:
                mesh_options = dict(mesher=viz.mesher, mesh_resolution=viz.surf_resolution,
                                    adaptivity=viz.adaptivity, reduction_factor=viz.reduction_factor,
                                    max_error=viz.max_error)
        imports.append(SourceImport.plan(
            source, slot=slot, name=name, cache_option=config.cache_option, cache_root=config.cache_path,
            grid=ch.viz.volume or ch.viz.surface,
            **mesh_options,
            force_remaking_files=ch.force_remaking_files,
        ))
    batch = ImportBatch(name=config.name, channels=imports, cache_option=config.cache_option,
                        cache_path=config.cache_path, dynamic_scale=config.dynamic_scale)
    return _request(batch, context=context, holder=holder, visualization=tuple(ch.viz for ch in config.channels),
                    slice_cube_mode=config.slice_cube_mode, independent=independent,
                    update_data=update_data, update_settings=update_settings, append=holder is None,
                    overwrite_background_color=overwrite_background_color,
                    overwrite_render_settings=overwrite_render_settings)


def _request(model: ImportBatch, *, context, holder, targets=(), **options) -> ImportRequest:
    """Resolve storage and capture the live bindings guarded by this job."""
    request = ImportRequest(
        model=model, scene=context.scene, holder=holder, targets=targets, **options,
        original_bindings=tuple(_binding(n, ch) for n, ch in zip(targets, model.channels)),
        registration=holder.get("_MiN_stream_id") if holder is not None else None,
    )
    request.validate_target(context)
    if request.update_data:
        for item in model.channels:
            item.cache_path = channel_cache_path(item.cache_option, item.cache_root, item.data.source)
    return request


def _reserved_slots(dataset: Dataset) -> set[int]:
    """Reserve live imports, unloaded imports and orphaned affine helpers."""
    keys = {graph_key(node) for node in dataset._imports()}
    for obj in dataset.objects.values():
        keys.update(node.name.removeprefix("channel_affine_") for node in obj.node_tree.nodes
                    if node.name.startswith("channel_affine_ch_id"))
    return {int(key[5:]) for key in keys if key.startswith("ch_id") and key[5:].isdigit()}


def allocate_slot(source: SourceModel, used: set[int]) -> int:
    """Prefer the file channel index, reserving each slot once per batch."""
    slot = source.ix if source.ix not in used else max(used) + 1
    used.add(slot)
    return slot


def check_units(dataset: Dataset, source: SourceModel):
    holder = dataset.holder
    if holder.DATASET_INPUT_SCALE in holder.object and source.unit != holder.object[holder.DATASET_INPUT_SCALE]:
        raise ValueError("All sources must use the same spatial units as the holder")


def retry_import(obj, pending, source, name, *, mesh):
    """Reuse an interrupted binding, leaving disabled recipe channels alone."""
    managed = set(reload.imports(obj))
    return next((node for node in obj._import_nodes()
                 if node not in pending and node not in managed and node.get("_MiN_unloaded")
                 and node.label == name and ("Grid" in node.outputs) != mesh
                 and node.inputs["original_path"].default_value == source.source
                 and node.inputs["channel_ix"].default_value == source.ix), None)


def node_request(dataset: Dataset, pending: dict[bpy.types.Node, SourceImport], *,
                 dynamic_scale: bool = False) -> ImportRequest:
    """Stage selected imports using their requested settings, without changing active sockets."""
    holder = dataset.holder.object
    # New grids carry their own mode on the queued node. A replacement
    # supplies its prospective mode without touching the old sockets.
    model = ImportBatch(channels=list(pending.values()), name=holder.name,
                        cache_option=holder.get("_MiN_cache_option", "IN_RAM"),
                        cache_path=holder.get("_MiN_cache_path", ""), dynamic_scale=dynamic_scale)
    return _request(model, context=bpy.context, holder=holder, targets=tuple(pending), append=True)


def bind_pending_imports(dataset: Dataset, pending: dict[bpy.types.Node, SourceImport]):
    """Prepare and bind explicit nodes in one data-only job, without recipes."""
    if not pending:
        from ..streaming.handlers import reconcile_imports
        reconcile_imports(dataset)
        return
    run_import(node_request(dataset, pending), dataset=dataset)


@dataclass
class ImportJob:
    """Own the pending export or RAM read until the dataset can use its result.

    Once ready, use job.model for the update. A file worker returns generated
    imports for the reopenable sources. RAM samples live on job.stream until
    the dataset binds the grid buffer and mesh helpers.
    """

    request: ImportRequest
    stream: "StreamingDataset | None" = None
    worker: LocalFileProcess | None = None
    reload_cache: TemporaryDirectory | None = None
    ready: bool = False
    closed: bool = False

    @property
    def model(self) -> ImportBatch:
        return self.request.model

    def poll(self, context) -> bool:
        """Advance a modal job without applying anything to the target holder."""
        if self.closed:
            raise RuntimeError("Import job is closed")
        self.request.validate_target(context)
        if not self.ready:
            if self.stream is not None:
                self.ready = self.stream.refresh()
            elif self.worker is not None and self.worker.poll() is not None:
                products = self.worker.result()
                for ch in self.model.channels:
                    if ch.identifier in products:
                        ch.products = products[ch.identifier]
                self.ready = _prepare_ram(self, context, modal=True)
        return self.ready

    def close(self):
        """Release only uncommitted resources, including a cancelled first RAM read."""
        if self.closed:
            return
        self.closed = True
        if self.worker is not None:
            self.worker.close()
        if self.stream is not None:
            self.stream.cancel_load()
        if self.reload_cache is not None:
            self.reload_cache.cleanup()


def _prepare_ram(job, context, *, modal):
    """Stage incoming RAM grids together with bindings retained by this edit."""
    from ..streaming.dataset import StreamingDataset, recover_channels
    from ..streaming.handlers import stream_for_holder

    request, model = job.request, job.model
    if not any(ch.in_ram for ch in model.channels):
        return True
    retained, missing = [], {}
    origin = None
    if request.holder is not None:
        dataset = Dataset.from_holder(request.holder)
        if request.append:
            nodes = [n for n in dataset._ram_imports() if n not in request.targets]
        else:
            nodes = [n for n in dataset._ram_imports() if n in request.independent]
        if nodes:
            retained, missing = recover_channels(nodes, stream_for_holder(request.holder))
            origin = -dataset.holder.dataset_intermediate_bbox[0]
    pending: dict[bpy.types.Node, str | None] = {
        node: ch.binding_id for node, ch in zip(request.targets, model.channels) if ch.in_ram
    }
    if request.holder is not None and not request.append:
        pending.update((node, None) for node in reload.dataset_imports(dataset))
    planned = tuple((ch.binding_id, kind)
                    for ch, viz in zip(model.channels, request.visualization)
                    if ch.in_ram
                    for kind in ("volume", "surface", "labelmask") if getattr(viz, kind))
    job.stream = StreamingDataset(context, model, retained=retained, origin=origin)
    job.stream.unavailable.update(missing)
    # Placement and animation must span the whole edit, including the file subset.
    return job.stream.begin_load(
        request.holder, model, interactive=modal, pending_imports=pending, recipes=planned,
        append=request.append or bool(request.independent),
    )


def _prepare_files(job: ImportJob, *, modal: bool):
    """Reuse each cache independently and send only reopenable misses to one worker."""
    local, remote = [], []
    for item in job.model.channels:
        if item.in_ram or (item.files_ready and not item.force_remaking_files):
            continue
        if generate.prepare_channel_files(item, cached_only=True) is not None:
            continue
        check_source_access(item.data.source)
        if len(job.request.targets) == 1 and item.force_remaking_files:
            # Leave the currently bound files intact if the replacement is cancelled.
            cache = Path(item.cache_path)
            job.reload_cache = TemporaryDirectory(dir=cache.parent, prefix=cache.name + "-", delete=False)
            item.cache_path = job.reload_cache.name
        if modal and not item.data.is_anonymous:
            remote.append(item)
        else:
            local.append(item)
    if local:
        generate_local_files(job.model.model_copy(update={"channels": local}))
    if remote:
        job.worker = LocalFileProcess(
            job.model.model_copy(update={"channels": remote}),
            blender_binary=bpy.app.binary_path, package_name=__package__.rsplit(".", 1)[0],
        )


def prepare_data(request: ImportRequest, *, context=None, modal=False) -> ImportJob:
    """Obtain the data needed for this update before editing the dataset's nodes.

    File imports need paths, node input values and display metadata for each
    requested representation. Reuse supplied file descriptors, check the
    cache or export missing data. Supplied descriptors are trusted without
    reopening every file. RAM imports stage the first view's samples and
    metadata on a stream. Settings-only updates reuse the existing bindings
    and skip both paths.

    An append request contains only the incoming sources. Existing
    RAM channels retain their samples unless the view or shared budget requires
    another level.

    For an edit, request.targets identifies the new Blender nodes whose
    Include controls determine whether their first read is needed.

    A synchronous job is ready on return. For a modal job, poll until ready
    before calling apply_import. Close the job if the caller cancels.
    """
    context = context or bpy.context
    request.validate_target(context)
    job = ImportJob(request)
    try:
        if not request.update_data:
            job.ready = True
            return job
        _prepare_files(job, modal=modal)
        if job.worker is not None:
            return job
        job.ready = _prepare_ram(job, context, modal=modal)
        return job
    except Exception:
        job.close()
        raise


@contextmanager
def _preserve_selection(context):
    """Object creation uses bpy operators that replace the current selection."""
    layer = context.view_layer
    active = layer.objects.active
    selected = set(context.selected_objects)
    try:
        yield
    finally:
        current = set(context.selected_objects)
        for obj in current ^ selected:
            obj.select_set(obj in selected, view_layer=layer)
        layer.objects.active = active


def apply_import(job: ImportJob, *, context=None, dataset=None) -> Dataset | None:
    """Apply a ready job once on Blender's main thread and return the live dataset.

    Revalidate the original target after any wait, apply scene-wide options
    and delegate object and node changes to Dataset._apply_batch. On success
    the dataset takes over the RAM stream. Call job.close() on failure.
    """
    if job.closed or not job.ready:
        raise RuntimeError("Import job is not ready")
    request = job.request
    context = context or bpy.context
    request.validate_target(context)
    if not request.update_data and not request.update_settings:
        job.close()
        return None

    if dataset is not None and (
            dataset.scene.scene != request.scene or dataset.holder.object != request.holder):
        raise ValueError("The dataset does not match the prepared import target")
    if dataset is None and request.holder is not None:
        dataset = Dataset._from_scene(request.scene, request.holder)
    if not request.visualization and not request.targets:
        raise ValueError("Applying a data batch requires explicit import nodes")
    if dataset is not None and not request.append and request.update_data:
        current = {n for n in dataset._imports() if is_bound(n)}
        current.difference_update(reload.dataset_imports(dataset))
        if current != set(request.independent) or dataset.holder.object.get("_MiN_stream_id") != request.registration:
            raise ValueError("The dataset changed during preparation. Retry the reload.")
    if request.targets:
        if dataset is None:
            raise ValueError("Explicit targets require an existing dataset")
        if dataset.holder.object.get("_MiN_stream_id") != request.registration:
            raise ValueError("The RAM bindings changed during preparation. Retry the import.")
        live = set(dataset._imports())
        for node, ch, original in zip(request.targets, job.model.channels, request.original_bindings, strict=True):
            if node not in live or _binding(node, ch) != original:
                raise ValueError("The target import node changed during preparation")
    if request.update_data and any(not ch.in_ram and not ch.files_ready for ch in job.model.channels):
        raise ValueError("Missing data for the target import node")
    if job.stream is not None:
        # Fail before touching applied settings, binding IDs or packed samples.
        from ..streaming import handlers
        incoming = {item.binding_id for item in job.model.channels}
        for channel in job.stream.channels:
            if channel.product == "label_mesh" and channel.error and channel.binding in incoming:
                raise ValueError(channel.error)
        handlers._ensure_timer()
    if request.update_settings:
        if request.overwrite_background_color:
            set_background_color(request.visualization)
        if request.overwrite_render_settings:
            set_render_settings()
    with _preserve_selection(context):
        if dataset is None:
            dataset = Dataset._from_scene(request.scene)
        from ..streaming.label_meshes import stage_helpers
        with stage_helpers(request.scene, job.stream.channels if job.stream else ()) as helpers:
            dataset._apply_batch(request, job.stream, helpers=helpers)
        # Blender now owns the attached stream and any newly bound VDB paths.
        job.stream = None
        job.reload_cache = None
    job.close()
    return dataset


def run_import(request: ImportRequest, *, context=None, dataset=None) -> Dataset | None:
    """Prepare and apply synchronously without selecting the dataset in the GUI."""
    job = prepare_data(request, context=context)
    try:
        return apply_import(job, context=context, dataset=dataset)
    finally:
        job.close()
