"""Coordinate imports for the GUI and synchronous callers.

DatasetModel describes what to load. prepare_data obtains the inputs that
Blender's import nodes will use. apply_import selects the target and hands
those inputs to Dataset._apply_batch, which builds or updates the live
Blender objects and connects their nodes.
"""
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import bpy

from ..blender_objects import recipes
from ..data_model import (
    ChannelModel, ChannelVizModel, DatasetModel, ImportBatch, SourceImport, SourceModel,
    unique_channel_name,
)
from ..io.artifacts import file_revision
from ..handle_blender_structs.dependent_props import valid_reload_object
from ..io import generate
from ..io.generate import channel_cache_path, generate_local_files
from ..io.local_file_process import LocalFileProcess
from ..nodes.geometry.utilities._import_access import applied_settings, is_bound, reference_level, scale_mode
from .dataset import Dataset
from .scene import set_background_color, set_render_settings
from .sources import source_id

if TYPE_CHECKING:
    from .in_memory import StreamingDataset


def _binding(node, source):
    """Job-local guard against applying a late export over a newer Blender edit."""
    # RAM delivery may change the packed offsets and sample dimensions during export.
    keys = {"Source", "Scale Mode", "original_path", "channel_ix", "scale", "resolution",
            "template_str", "cache_dir", "dataset_hash", "masked"}
    inputs = tuple((s.name, s.default_value, s.is_linked) for s in node.inputs
                   if s.name in keys or s.name.startswith("Affine "))
    return (source_id(node), node.id_data.session_uid, node.as_pointer(), node.get("_MiN_unloaded"),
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
    # Replacing one use of a shared source can change its ID on commit.
    original_bindings: tuple[tuple, ...] = ()
    # Independent inputs are owned by Blender. Hold only job-local references
    # so a modal reload can verify that the same graph is still present.
    independent: tuple[bpy.types.Node, ...] = ()
    registration: int | None = None

    def validate_target(self, context):
        if context.scene != self.scene:
            raise ValueError("The import scene is no longer active")
        if self.holder is not None and not valid_reload_object(self.holder, self.scene):
            raise ValueError("The reload holder is no longer available")


def build_request(
    model: DatasetModel, *, context=None, holder=None, update_data=True, update_settings=True,
    overwrite_background_color=False, overwrite_render_settings=False, append=False, reserved_slots=(),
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
    used = set(reserved_slots)
    recipe_slots: dict[int, set[int]] = {}
    if holder is not None and not append:
        ds = Dataset.from_holder(holder)
        managed = set(recipes.dataset_imports(ds))
        preserved = []
        for node in ds._imports():
            index = source_id(node).removeprefix("ch_id")
            if not index.isdigit():
                continue
            if node not in managed:
                used.add(int(index))
                if is_bound(node):
                    preserved.append(node)
            elif "channel_ix" in node.inputs:
                recipe_slots.setdefault(node.inputs["channel_ix"].default_value, set()).add(int(index))
        independent = tuple(preserved)
        if independent and update_data:
            check_units(ds, config.channels[0].source)
    imports = []
    for name, ch in zip(config.sources, config.channels):
        source = ch.source
        # Reuse the recipe's slot even if another import occupies the file index.
        existing = recipe_slots.get(source.ix, set()) - used
        if existing:
            slot = min(existing)
            used.add(slot)
        else:
            slot = allocate_slot(source, used)
        imports.append(SourceImport.plan(
            source, slot=slot, name=name, cache_option=config.cache_option, cache_root=config.cache_path,
            grid=ch.viz.volume or ch.viz.surface,
            mesh_resolution=ch.viz.surf_resolution if ch.viz.labelmask else None,
            force_remaking_files=ch.force_remaking_files,
        ))
    batch = ImportBatch(name=config.name, channels=imports, cache_option=config.cache_option,
                        cache_path=config.cache_path, dynamic_scale=config.dynamic_scale)
    return _request(batch, context=context, holder=holder, visualization=tuple(ch.viz for ch in config.channels),
                    slice_cube_mode=config.slice_cube_mode, independent=independent,
                    update_data=update_data, update_settings=update_settings, append=append or holder is None,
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
    """Reserve orphaned helpers and shader branches as well as unloaded nodes."""
    keys = {source_id(node) for node in dataset._imports()}
    for obj in dataset.objects.values():
        keys.update(node.name.removeprefix("channel_affine_") for node in obj.node_tree.nodes
                    if node.name.startswith("channel_affine_ch_id"))
        for mat in obj.object.data.materials:
            if mat and mat.node_tree:
                keys.update(node["_MiN_source_id"] for node in mat.node_tree.nodes if "_MiN_source_id" in node)
    return {int(key[5:]) for key in keys if key.startswith("ch_id") and key[5:].isdigit()}


def allocate_slot(source: SourceModel, used: set[int]) -> int:
    """Prefer the file channel index, reserving each slot once per batch."""
    slot = source.ix if source.ix not in used else max(used) + 1
    used.add(slot)
    return slot


def _storage(holder):
    return dict(name=holder.name, cache_option=holder["_MiN_cache_option"],
                cache_path=holder["_MiN_cache_path"], dynamic_scale=holder["_MiN_scale"] == "DYNAMIC")


def check_units(dataset: Dataset, source: SourceModel):
    holder = dataset.holder
    if holder.DATASET_INPUT_SCALE in holder.object and source.unit != holder.object[holder.DATASET_INPUT_SCALE]:
        raise ValueError("All sources must use the same spatial units as the holder")


def build_channels_request(dataset: Dataset, channels: Iterable[SourceModel | ChannelModel]) -> ImportRequest:
    """Append default recipes without changing the source or its file index."""
    holder = dataset.holder.object
    names = dataset._source_names()
    representations = (dataset.volume, dataset.surface, dataset.labelmask)
    geometry = any(node.name.startswith("SLICE_CUBE_ch_id")
                   for obj in representations if obj.exists for node in obj.node_tree.nodes)
    incoming: list[ChannelModel] = []
    output_names: set[str] = set()
    for channel in channels:
        if isinstance(channel, SourceModel):
            channel = ChannelModel(source=channel)
        check_units(dataset, channel.source)
        if not (channel.viz.volume or channel.viz.surface or channel.viz.labelmask):
            raise ValueError("Select a representation for the new channel")
        primary = next(obj for obj in representations if getattr(channel.viz, obj.local_name))
        kind = primary.local_name
        ix = (len(primary.channels) if primary.exists else 0) + sum(getattr(ch.viz, kind) for ch in incoming)
        channel = channel.model_copy(update={"viz": channel.viz._for_channel(ix, channel.source.name)})
        used = output_names.copy()
        for obj in representations:
            if obj.exists and getattr(channel.viz, obj.local_name):
                used.update(obj.channels)
        # Keep equal source and output labels aligned when both need a suffix.
        if channel.name == channel.source.name:
            used.update(names)
        name = unique_channel_name(channel.name, used)
        source_name = name if channel.name == channel.source.name else unique_channel_name(channel.source.name, names)
        names.add(source_name)
        output_names.add(name)
        incoming.append(channel.model_copy(update={
            "source": channel.source.model_copy(update={"name": source_name}),
            "viz": channel.viz.model_copy(update={"name": name}),
        }))
    model = DatasetModel(
        channels=incoming, **_storage(holder),
        slice_cube_mode="GEOMETRY" if geometry else "SHADER",
    )
    return build_request(model, holder=holder, update_settings=False, append=True,
                         reserved_slots=_reserved_slots(dataset))


def retry_import(obj, pending, source, name):
    """Reuse an interrupted grid binding, leaving disabled recipe channels alone."""
    managed = set(recipes.imports(obj))
    return next((node for node in obj._import_nodes()
                 if node not in pending and node not in managed and node.get("_MiN_unloaded")
                 and node.label == name and "Grid" in node.outputs
                 and node.inputs["original_path"].default_value == source.source
                 and node.inputs["channel_ix"].default_value == source.ix), None)


def node_request(dataset: Dataset, pending: dict[bpy.types.Node, SourceImport], *,
                 dynamic_scale: bool | None = None) -> ImportRequest:
    """Stage selected imports using their requested settings, without changing active sockets."""
    holder = dataset.holder.object
    options = _storage(holder)
    if dynamic_scale is not None:
        options["dynamic_scale"] = dynamic_scale
    model = ImportBatch(channels=list(pending.values()), **options)
    return _request(model, context=bpy.context, holder=holder, targets=tuple(pending), append=True)


def bind_pending_imports(dataset: Dataset, pending: dict[bpy.types.Node, SourceImport]):
    """Prepare and bind explicit nodes in one data-only job, without recipes."""
    holder = dataset.holder.object
    if not pending:
        from .streams import stream_for_holder, _refresh_scene

        # Removing an import or editing Include can change the active RAM set.
        if stream_for_holder(holder) is not None:
            _refresh_scene(dataset.scene.scene)
        return
    run_import(node_request(dataset, pending), dataset=dataset)


@dataclass
class ImportJob:
    """Own the pending export or RAM read until the dataset can use its result.

    Once ready, use job.model for the update. A file worker returns generated
    imports for the reopenable sources. RAM samples live on job.stream until
    the dataset writes them to the holder.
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


def _reopen_grids(nodes):
    """Recover each applied RAM binding once. Unavailable inputs keep their packed view."""
    channels = {}
    missing = {}
    for node in nodes:
        key = source_id(node)
        if key in channels or key in missing:
            continue
        settings = applied_settings(node)
        path = settings.path
        try:
            if path.startswith("array://"):
                raise ValueError("The original array is unavailable. Supply a replacement source.")
            data = SourceModel.from_file(bpy.path.abspath(path), channel=settings.channel,
                                         resolution=reference_level(node),
                                         axes_order=node.get("_MiN_axes"))
            channels[key] = SourceImport.plan(data, slot=int(key[5:]), name=node.label)
        except Exception as exc:
            missing[key] = (path, f"{node.label or node.name}: {exc}")
    return list(channels.values()), missing


def _prepare_ram(job, context, *, modal):
    """Stage only RAM channels. File destinations are already resolved per artifact."""
    from .in_memory import StreamingDataset
    from .streams import stream_for_holder

    request, model = job.request, job.model
    channels = [ch for ch in model.channels if ch.in_ram]
    if not channels:
        return True
    previous = None
    missing = {}
    replacing = set(request.targets)
    if request.holder is not None:
        previous = stream_for_holder(request.holder)
        live = set(Dataset.from_holder(request.holder)._ram_imports())
        if not request.append:
            replacing = live.difference(request.independent)
        retained = live - replacing
        if not retained:
            previous = None
        elif previous is None:
            reopened, missing = _reopen_grids(retained)
            channels.extend(reopened)
    ram = model.model_copy(update={"channels": channels, "cache_option": "IN_RAM"})
    pending = {node: ch.identifier for node, ch in zip(request.targets, model.channels)
               if ch.in_ram}
    planned = tuple((ch.identifier, kind)
                    for ch, viz in zip(model.channels, request.visualization)
                    if ch.in_ram
                    for kind in ("volume", "surface") if getattr(viz, kind))
    job.stream = StreamingDataset(context, ram, previous=previous, replacing=replacing)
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
        current.difference_update(recipes.dataset_imports(dataset))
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
    elif request.append and dataset is not None:
        # A modal export can outlive another append to this same holder.
        occupied = _reserved_slots(dataset)
        names = dataset._source_names()
        if any(ch.slot in occupied or ch.name in names for ch in job.model.channels):
            raise ValueError("The dataset changed during import. Retry adding these channels.")
    if request.update_data and any(not ch.in_ram and not ch.files_ready for ch in job.model.channels):
        raise ValueError("Missing data for the target import node")
    if request.update_settings:
        if request.overwrite_background_color:
            set_background_color(request.visualization)
        if request.overwrite_render_settings:
            set_render_settings()
    with _preserve_selection(context):
        if dataset is None:
            dataset = Dataset._from_scene(request.scene)
        dataset._apply_batch(request, job.stream)
        # Blender now owns the attached stream and any newly bound VDB paths.
        job.stream = None
        job.reload_cache = None
        if len(request.targets) == 1:
            item, = request.model.channels
            holder = dataset.holder.object
            if not any(source_id(n) != item.identifier and is_bound(n) for n in dataset._imports()):
                holder["_MiN_source"] = item.data.source
                node, = request.targets
                dynamic = scale_mode(node) == "Multiscale"
                holder["_MiN_scale"] = ("DYNAMIC" if dynamic and holder["_MiN_cache_option"] == "IN_RAM"
                                        else str(item.data.dataset_resolution))
    job.close()
    return dataset


def run_import(request: ImportRequest, *, context=None, dataset=None) -> Dataset | None:
    """Prepare and apply synchronously without selecting the dataset in the GUI."""
    job = prepare_data(request, context=context)
    try:
        return apply_import(job, context=context, dataset=dataset)
    finally:
        job.close()
