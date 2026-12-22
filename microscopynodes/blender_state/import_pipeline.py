"""Coordinate imports for the GUI and synchronous callers.

DatasetModel describes what to load. prepare_data obtains the inputs that
Blender's import nodes will use. apply_import selects the target and hands
those inputs to Dataset._apply_batch, which builds or updates the live
Blender objects and connects their nodes.
"""
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import bpy

from ..blender_objects import recipes
from ..data_model import (
    ChannelModel, ChannelVizModel, DatasetModel, ImportBatch, SourceImport, SourceModel,
    unique_channel_name,
)
from ..io.artifacts import ChannelImportModel
from ..handle_blender_structs.dependent_props import valid_reload_object
from ..file_to_array.options import resolve_cache
from ..io.generate import generate_local_files
from ..io.local_file_process import LocalFileProcess
from .dataset import Dataset
from .scene import set_background_color, set_render_settings
from .sources import source_id

if TYPE_CHECKING:
    from .in_memory import StreamingDataset


@dataclass(frozen=True)
class ImportRequest:
    model: ImportBatch
    visualization: tuple[ChannelVizModel, ...]
    slice_cube_mode: str
    scene: bpy.types.Scene
    holder: bpy.types.Object | None
    update_data: bool
    update_settings: bool
    overwrite_background_color: bool
    overwrite_render_settings: bool
    append: bool = False
    # Keep explicit node targets on the main thread in batch order.
    targets: tuple[bpy.types.Node, ...] = ()
    # Replacing one use of a shared source can change its ID on commit.
    original_ids: tuple[str, ...] = ()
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
    model: DatasetModel | ImportBatch, *, context=None, holder=None, update_data=True, update_settings=True,
    overwrite_background_color=False, overwrite_render_settings=False, append=False, reserved_slots=(), targets=(),
) -> ImportRequest:
    """Freeze caller options and editable fields without copying lazy arrays or reading data."""
    context = context or bpy.context
    if targets and (not isinstance(model, ImportBatch) or len(targets) != len(model.channels)):
        raise ValueError("Explicit targets require one node per prepared source")
    if not model.channels:
        raise ValueError("Import requires at least one source channel")
    if holder is None and update_settings and not update_data:
        raise ValueError("A settings-only update requires a reload holder")
    independent = ()
    visualization: tuple[ChannelVizModel, ...] = ()
    slice_cube_mode = "SHADER"
    if isinstance(model, DatasetModel):
        # Snapshot visualization independently. RAM and file workers only
        # receive the data batch, including explicit requested artifacts.
        channels = [ch.model_copy(update={"viz": ChannelVizModel.model_validate(dict(ch.viz))})
                    for ch in model.channels]
        config = DatasetModel(**{**dict(model), "channels": channels})
        visualization = tuple(ch.viz for ch in config.channels)
        slice_cube_mode = config.slice_cube_mode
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
                    if not node.get("_MiN_unloaded"):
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
            products: dict[Literal["grid", "label_mesh"], ChannelImportModel] = {}
            if ch.viz.volume or ch.viz.surface:
                products["grid"] = ChannelImportModel()
            if ch.viz.labelmask:
                products["label_mesh"] = ChannelImportModel()
            imports.append(SourceImport(
                data=source, slot=slot, name=name, products=products,
                mesh_resolution=ch.viz.surf_resolution if ch.viz.labelmask else 0,
                force_remaking_files=ch.force_remaking_files,
            ))
        model = ImportBatch(name=config.name, channels=imports, cache_option=config.cache_option,
                            cache_path=config.cache_path, dynamic_scale=config.dynamic_scale)
    for item in model.channels:
        item.data = item.data.model_copy(update={"affine": [row[:] for row in item.data.affine]})
    request = ImportRequest(
        model=model, visualization=visualization, slice_cube_mode=slice_cube_mode,
        scene=context.scene, holder=holder,
        update_data=update_data, update_settings=update_settings,
        overwrite_background_color=overwrite_background_color,
        overwrite_render_settings=overwrite_render_settings, append=append or holder is None,
        targets=targets, independent=independent, original_ids=tuple(source_id(node) for node in targets),
        registration=holder.get("_MiN_stream_id") if holder is not None else None,
    )
    request.validate_target(context)
    if update_data:
        resolve_cache(request.model)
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


def bind_pending_imports(dataset: Dataset, pending: dict[bpy.types.Node, SourceImport]):
    """Prepare and bind explicit nodes in one data-only job, without recipes."""
    holder = dataset.holder.object
    if not pending:
        from .streams import stream_for_holder, _refresh_scene

        # Removing an import or editing Include can change the active RAM set.
        if stream_for_holder(holder) is not None:
            _refresh_scene(dataset.scene.scene)
        return
    model = ImportBatch(channels=list(pending.values()), **_storage(holder))
    request = build_request(model, holder=holder, append=True, update_settings=False,
                            targets=tuple(pending))
    run_import(request, dataset=dataset)


@dataclass
class ImportJob:
    """Own the pending export or RAM read until the dataset can use its result.

    Once ready, use job.model for the update. A file worker returns generated
    imports for the reopenable sources. RAM samples live on job.stream until
    the dataset writes them to the holder.
    """

    request: ImportRequest
    model: ImportBatch
    stream: "StreamingDataset | None" = None
    worker: LocalFileProcess | None = None
    ready: bool = False
    closed: bool = False

    def poll(self, context) -> bool:
        """Advance a modal job without applying anything to the target holder."""
        if self.closed:
            raise RuntimeError("Import job is closed")
        self.request.validate_target(context)
        if not self.ready:
            if self.stream is not None:
                self.ready = self.stream.refresh()
            elif self.worker is not None and self.worker.poll() is not None:
                result = self.worker.result()
                # A worker only sees reopenable sources. Merge its artifacts without
                # losing anonymous arrays or lazy reader state on the original request.
                products = {ch.identifier: ch.products for ch in result.channels}
                for ch in self.model.channels:
                    if ch.identifier in products:
                        ch.products = products[ch.identifier]
                self.ready = True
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


def _include_independent_grids(request, previous, nodes):
    """Reopen saved RAM inputs, or export them before replacing a packed holder."""
    channels = request.model.channels.copy()
    opened = {c.channel.identifier: c.channel.data for c in previous.channels} if previous else {}
    used = {c.identifier for c in channels}
    for node in nodes:
        key = source_id(node)
        if key in used:
            continue
        data = opened.get(key)
        if data is None:
            path = node.inputs["original_path"].default_value
            if path.startswith("array://"):
                raise ValueError(f"Cannot reopen the anonymous array for {node.label!r} outside its original session")
            data = SourceModel.from_file(path, channel=node.inputs["channel_ix"].default_value,
                                         resolution=node.inputs["scale"].default_value)
        channels.append(SourceImport(data=data, slot=int(key[5:]), name=node.label,
                                     products={"grid": ChannelImportModel()}))
        used.add(key)
    model = request.model.model_copy(update={"channels": channels})
    resolve_cache(model)
    return model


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
    model = request.model
    job = ImportJob(request, model)
    try:
        retained = [n for n in request.independent if "Source" in n.inputs
                    and n.inputs["Source"].default_value == "In RAM"]
        previous = None
        if request.update_data and (request.append or retained) and request.holder is not None:
            from .streams import stream_for_holder
            previous = stream_for_holder(request.holder)
            if retained and (previous is None or model.cache_option != "IN_RAM"):
                model = job.model = _include_independent_grids(request, previous, retained)

        if not request.update_data:
            job.ready = True
        elif model.cache_option == "IN_RAM":
            from .in_memory import StreamingDataset

            if request.append and request.holder is not None and previous is None and any(
                    not node.get("_MiN_unloaded") and "Source" in node.inputs
                    and node.inputs["Source"].default_value == "In RAM"
                    for node in Dataset.from_holder(request.holder)._imports()):
                raise ValueError("Reload the existing RAM sources before adding channels")
            pending = {node: ch.identifier for node, ch in zip(request.targets, model.channels)}
            planned_recipes = tuple(
                (ch.identifier, kind)
                for ch, viz in zip(model.channels, request.visualization)
                for kind in ("volume", "surface") if getattr(viz, kind)
            )
            replacing = set(pending)
            if retained:
                replacing = set(Dataset.from_holder(request.holder)._imports()).difference(retained)
            job.stream = StreamingDataset(context, model, previous=previous, replacing=replacing)
            job.ready = job.stream.begin_load(
                request.holder, model, interactive=modal, pending_imports=pending, recipes=planned_recipes,
                append=request.append or bool(retained),
            )
        elif model.local_files_exist and not any(ch.force_remaking_files for ch in model.channels):
            job.ready = True
        elif generate_local_files(model, cached_only=True) is not None:
            job.ready = True
        elif not modal:
            generate_local_files(model)
            job.ready = True
        else:
            local = [ch for ch in model.channels if ch.data.is_anonymous]
            if local:
                generate_local_files(model.model_copy(update={"channels": local}))
            reopenable = [ch for ch in model.channels if not ch.data.is_anonymous]
            if reopenable:
                job.worker = LocalFileProcess(
                    model.model_copy(update={"channels": reopenable}),
                    blender_binary=bpy.app.binary_path, package_name=__package__.rsplit(".", 1)[0],
                )
            else:
                job.ready = True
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
        current = {n for n in dataset._imports() if not n.get("_MiN_unloaded")}
        current.difference_update(recipes.dataset_imports(dataset))
        if current != set(request.independent) or dataset.holder.object.get("_MiN_stream_id") != request.registration:
            raise ValueError("The dataset changed during preparation. Retry the reload.")
    if request.targets:
        if dataset is None:
            raise ValueError("Explicit targets require an existing dataset")
        live = set(dataset._imports())
        for node, original in zip(request.targets, request.original_ids, strict=True):
            if node not in live or source_id(node) != original:
                raise ValueError("The target import node changed during preparation")
    elif request.append and dataset is not None:
        # A modal export can outlive another append to this same holder.
        occupied = _reserved_slots(dataset)
        names = dataset._source_names()
        if any(ch.slot in occupied or ch.name in names for ch in job.model.channels):
            raise ValueError("The dataset changed during import. Retry adding these channels.")
    if request.update_settings:
        if request.overwrite_background_color:
            set_background_color(request.visualization)
        if request.overwrite_render_settings:
            set_render_settings()
    with _preserve_selection(context):
        if dataset is None:
            dataset = Dataset._from_scene(request.scene)
        # Extra products belong to existing nodes, never to the recipe builder.
        extra = job.model.channels[len(request.model.channels):]
        converted = {ch.identifier: ch for ch in extra if ch.products["grid"].file_backed}
        dataset._apply_batch(request.model, request.visualization, slice_cube_mode=request.slice_cube_mode,
                               update_data=request.update_data, update_settings=request.update_settings,
                               stream=job.stream, append=request.append, targets=request.targets,
                               independent=request.independent, converted=converted)
        job.stream = None  # The scene now owns the attached stream.
    job.close()
    return dataset


def run_import(request: ImportRequest, *, context=None, dataset=None) -> Dataset | None:
    """Prepare and apply synchronously without selecting the dataset in the GUI."""
    job = prepare_data(request, context=context)
    try:
        return apply_import(job, context=context, dataset=dataset)
    finally:
        job.close()
