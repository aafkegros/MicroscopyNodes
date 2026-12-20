"""Coordinate imports for the GUI and synchronous callers.

DatasetModel describes what to load. prepare_data obtains the inputs that
Blender's import nodes will use. apply_import selects the target and hands
those inputs to Dataset.update_dataset, which builds or updates the live
Blender objects and connects their nodes.
"""
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

import bpy

from ..data_model import SourceModel, ChannelVizModel, DatasetModel, unique_channel_name
from ..handle_blender_structs.dependent_props import valid_reload_object
from ..io.artifacts import GeneratedImportsModel
from ..file_to_array.options import resolve_cache
from ..io.generate import generate_local_files
from ..io.local_file_process import LocalFileProcess
from .dataset import Dataset
from .scene import set_background_color, set_render_settings

if TYPE_CHECKING:
    from .in_memory import StreamingDataset


@dataclass(frozen=True)
class ImportRequest:
    model: DatasetModel
    scene: bpy.types.Scene
    holder: bpy.types.Object | None
    update_data: bool
    update_settings: bool
    overwrite_background_color: bool
    overwrite_render_settings: bool
    append: bool = False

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
    channels = [ch.model_copy(update={
        "data": ch.data.model_copy(update={"affine": [row[:] for row in ch.data.affine]}),
        # Revalidate script edits. Deep-copying a Colormap loses categorical interpolation.
        "viz": ChannelVizModel.model_validate(dict(ch.viz)),
        "generated": ch.generated.model_copy(deep=True),
    }) for ch in model.channels]
    # File indices are local to the array. Reserve explicit holder IDs first.
    used = {ch.dataset_ix for ch in channels if ch.dataset_ix is not None}
    if len(used) != sum(ch.dataset_ix is not None for ch in channels):
        raise ValueError("Duplicate dataset source ID")
    used.update(reserved_slots)
    for ch in channels:
        if ch.dataset_ix is None:
            ch.dataset_ix = ch.data.ix if ch.data.ix not in used else max(used) + 1
            used.add(ch.dataset_ix)
    request = ImportRequest(
        model=DatasetModel(**{**dict(model), "channels": channels}), scene=context.scene, holder=holder,
        update_data=update_data, update_settings=update_settings,
        overwrite_background_color=overwrite_background_color,
        overwrite_render_settings=overwrite_render_settings, append=append or holder is None,
    )
    request.validate_target(context)
    if update_data:
        resolve_cache(request.model)
    return request


def _reserved_slots(dataset: Dataset) -> set[int]:
    """Reserve orphaned helpers and shader branches as well as unloaded nodes."""
    from .sources import source_id
    from .streams import stream_for_holder

    keys = {source_id(node) for node in dataset.sources.nodes()}
    for obj in (dataset.volume, dataset.surface, dataset.labelmask):
        if not obj.exists:
            continue
        keys.update(node.name.removeprefix("channel_affine_") for node in obj.node_tree.nodes
                    if node.name.startswith("channel_affine_ch_id"))
        for mat in obj.object.data.materials:
            if mat and mat.node_tree:
                keys.update(node["_MiN_source_id"] for node in mat.node_tree.nodes if "_MiN_source_id" in node)
    stream = stream_for_holder(dataset.holder.object)
    if stream:
        keys.update(c.channel.identifier for c in stream.channels)
    return {int(key[5:]) for key in keys if key.startswith("ch_id") and key[5:].isdigit()}


def new_source_input(dataset: Dataset, source: SourceModel, name: str, *, slot=None) -> SourceModel:
    """Prepare a local input for either a default channel or a custom import node."""
    holder = dataset.holder.object
    if dataset.holder.DATASET_INPUT_SCALE in holder and source.data.unit != holder[dataset.holder.DATASET_INPUT_SCALE]:
        raise ValueError("All sources must use the same spatial units as the holder")
    return source.model_copy(update={
        "dataset_ix": slot, "generated": GeneratedImportsModel(),
        "viz": source.viz.model_copy(update={"name": name}),
    })


def build_channels_request(dataset: Dataset, channels: Iterable[SourceModel]) -> ImportRequest:
    """Allocate dataset IDs from Blender, leaving file indices and old bindings alone."""
    holder = dataset.holder.object
    names = set(dataset.sources)
    representations = (dataset.volume, dataset.surface, dataset.labelmask)
    geometry = any(node.name.startswith("SLICE_CUBE_ch_id")
                   for obj in representations if obj.exists for node in obj.node_tree.nodes)
    incoming = []
    for ch in channels:
        if not (ch.viz.volume or ch.viz.surface or ch.viz.labelmask):
            raise ValueError("Select a representation for the new channel")
        used = names.copy()
        for obj in representations:
            if obj.exists and getattr(ch.viz, obj.min_type.name.lower()):
                used.update(obj.bundle)
        name = unique_channel_name(ch.name, used)
        names.add(name)
        incoming.append(new_source_input(dataset, ch, name))
    model = DatasetModel(
        channels=incoming, name=holder.name, cache_option=holder["_MiN_cache_option"],
        cache_path=holder["_MiN_cache_path"], dynamic_scale=holder["_MiN_scale"] == "DYNAMIC",
        slice_cube_mode="GEOMETRY" if geometry else "SHADER",
    )
    return build_request(model, holder=holder, update_settings=False, append=True,
                         reserved_slots=_reserved_slots(dataset))


@dataclass
class ImportJob:
    """Own the pending export or RAM read until the dataset can use its result.

    Once ready, use job.model for the update. A file worker returns generated
    imports for the reopenable sources. RAM samples live on job.stream until
    the dataset writes them to the holder.
    """

    request: ImportRequest
    model: DatasetModel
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
                generated = {ch.identifier: ch.generated for ch in result.channels}
                for ch in self.model.channels:
                    if ch.identifier in generated:
                        ch.generated = generated[ch.identifier]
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


def prepare_data(request: ImportRequest, *, context=None, modal=False, pending_stream=None,
                 pending_imports=()) -> ImportJob:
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

    For an edit, pending_imports identifies the new Blender nodes whose
    Include controls determine whether their first read is needed.

    A synchronous job is ready on return. For a modal job, poll until ready
    before calling apply_import. Close the job if the caller cancels.
    """
    context = context or bpy.context
    request.validate_target(context)
    model = request.model
    job = ImportJob(request, model)
    try:
        if not request.update_data:
            job.ready = True
        elif model.cache_option == "IN_RAM":
            from .in_memory import StreamingDataset

            if pending_stream is not None:
                job.stream = pending_stream
                job.ready = True
            else:
                previous = None
                if request.append and request.holder is not None:
                    from .streams import stream_for_holder
                    previous = stream_for_holder(request.holder)
                    if previous is None and any(
                            not node.get("_MiN_unloaded") and "Source" in node.inputs
                            and node.inputs["Source"].default_value == "In RAM"
                            for node in Dataset.from_holder(request.holder).sources.nodes()):
                        raise ValueError("Reload the existing RAM sources before adding channels")
                job.stream = StreamingDataset(context, model, previous=previous)
                job.ready = job.stream.begin_load(
                    request.holder, model, interactive=modal, pending_imports=pending_imports, append=request.append,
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
    and delegate object and node changes to Dataset.update_dataset. On success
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

    if dataset is None:
        dataset = (Dataset.from_holder(request.holder, request.scene)
                   if request.holder is not None else Dataset(scene=request.scene, _defer=True))
    elif (dataset.scene.scene != request.scene or
          (dataset.holder.object if dataset.holder else None) != request.holder):
        raise ValueError("The dataset does not match the prepared import target")
    if request.append and request.holder is not None:
        # A modal export can outlive another append to this same holder.
        occupied = _reserved_slots(dataset)
        if any(ch.slot in occupied or ch.name in dataset.sources for ch in job.model.channels):
            raise ValueError("The dataset changed during import. Retry adding these channels.")
    if request.update_settings:
        if request.overwrite_background_color:
            set_background_color([ch.viz for ch in job.model.channels])
        if request.overwrite_render_settings:
            set_render_settings()
    with _preserve_selection(context):
        dataset.update_dataset(job.model, request.update_data, request.update_settings, job.stream,
                               append=request.append)
        job.stream = None  # The scene now owns the attached stream.
    job.close()
    return dataset


def run_import(request: ImportRequest, *, context=None, dataset=None, pending_stream=None) -> Dataset | None:
    """Prepare and apply synchronously without selecting the dataset in the GUI."""
    job = prepare_data(request, context=context, pending_stream=pending_stream)
    try:
        return apply_import(job, context=context, dataset=dataset)
    finally:
        job.close()
