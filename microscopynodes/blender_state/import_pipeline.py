"""Coordinate imports for the GUI and synchronous callers.

DatasetModel describes what to load. prepare_data obtains the inputs that
Blender's import nodes will use. apply_import selects the target and hands
those inputs to Dataset.update_dataset, which builds or updates the live
Blender objects and connects their nodes.
"""
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import bpy

from ..data_model import SourceModel, ChannelVizModel, DatasetModel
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
    channel_index: int | None = None

    def validate_target(self, context):
        if context.scene != self.scene:
            raise ValueError("The import scene is no longer active")
        if self.holder is not None and not valid_reload_object(self.holder, self.scene):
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
    for ch in channels:
        if ch.dataset_ix is None:
            ch.dataset_ix = ch.data.ix if ch.data.ix not in used else max(used) + 1
            used.add(ch.dataset_ix)
    request = ImportRequest(
        model=DatasetModel(**{**dict(model), "channels": channels}), scene=context.scene, holder=holder,
        update_data=update_data, update_settings=update_settings,
        overwrite_background_color=overwrite_background_color,
        overwrite_render_settings=overwrite_render_settings,
    )
    request.validate_target(context)
    if update_data:
        resolve_cache(request.model)
    return request


def build_channel_request(dataset: Dataset, channel: SourceModel) -> ImportRequest:
    """Request one new or previously disabled source, retaining all other bindings."""
    model = dataset.model
    if model is None or dataset.holder is None:
        raise ValueError("Adding a channel requires a loaded dataset with its source model")
    if not (channel.viz.volume or channel.viz.surface or channel.viz.labelmask):
        raise ValueError("Select a representation for the new channel")

    channels = list(model.channels)
    index = len(channels)
    slot = channel.data.ix
    for i, current in enumerate(channels):
        if (current.data.source == channel.data.source and current.data.ix == channel.data.ix
                and not (current.viz.volume or current.viz.surface or current.viz.labelmask)):
            index, slot = i, current.slot
            break
    else:
        used = {ch.slot for ch in channels}
        if slot in used:
            slot = max(used) + 1
    added = channel.model_copy(update={
        "dataset_ix": slot,
        "generated": GeneratedImportsModel(),
    })
    channels[index:index + 1] = [added]
    # Revalidate names and units across both old and new channels.
    combined = DatasetModel(**{**dict(model), "channels": channels})
    request = build_request(combined, holder=dataset.holder.object, update_settings=False)
    return replace(request, channel_index=index)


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

    For a build_channel_request, prepare only the selected source. Existing
    RAM channels retain their samples unless the view or shared budget requires
    another level. The complete model remains available for scene placement.

    For an edit, pending_imports identifies the new Blender nodes whose
    Include controls determine whether their first read is needed.

    A synchronous job is ready on return. For a modal job, poll until ready
    before calling apply_import. Close the job if the caller cancels.
    """
    context = context or bpy.context
    request.validate_target(context)
    model = request.model
    job = ImportJob(request, model)
    # File workers need only the new source. The Blender update still needs
    # every channel so existing outputs keep their bindings and bounds.
    files = model if request.channel_index is None else model.model_copy(
        update={"channels": [model.channels[request.channel_index]]})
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
                if request.channel_index is not None or pending_imports:
                    from .streams import stream_for_holder
                    previous = stream_for_holder(request.holder)
                job.stream = StreamingDataset(context, model, previous=previous)
                job.ready = job.stream.begin_load(
                    request.holder, model, interactive=modal, pending_imports=pending_imports,
                )
        elif files.local_files_exist and not any(ch.force_remaking_files for ch in files.channels):
            job.ready = True
        elif generate_local_files(files, cached_only=True) is not None:
            job.ready = True
        elif not modal:
            generate_local_files(files)
            job.ready = True
        else:
            local = [ch for ch in files.channels if ch.data.is_anonymous]
            if local:
                generate_local_files(files.model_copy(update={"channels": local}))
            reopenable = [ch for ch in files.channels if not ch.data.is_anonymous]
            if reopenable:
                job.worker = LocalFileProcess(
                    files.model_copy(update={"channels": reopenable}),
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
    if request.update_settings:
        if request.overwrite_background_color:
            set_background_color([ch.viz for ch in job.model.channels])
        if request.overwrite_render_settings:
            set_render_settings()
    with _preserve_selection(context):
        dataset.update_dataset(job.model, request.update_data, request.update_settings, job.stream,
                               channel_index=request.channel_index)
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
