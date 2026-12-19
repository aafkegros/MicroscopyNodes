from collections.abc import Mapping
from functools import cached_property
from types import MappingProxyType

import bpy

from ..blender_objects.labelmask import LabelmaskObject
from ..blender_objects.surface import SurfaceObject
from ..blender_objects.volume import VolumeObject
from ..blender_objects.factories import MinObjectFactory
from ..data_model import CacheOption, SourceModel, DatasetModel, FilePath, validate_channel_name
from ..handle_blender_structs.keyframe_handling import dataset_frame_bounds
from ..handle_blender_structs.min_keys import min_keys
from ..handle_blender_structs.node_handling import get_min_gn
from .scene import Scene


class Dataset:
    """Wrap the Blender objects belonging to one microscopy holder.

    A load keeps its input configuration for incremental imports. Attaching
    to a holder needs only Blender objects and never reconstructs that model.
    """

    def __init__(self, name: str = "Microscopy Dataset", *, cache_option: CacheOption = "IN_RAM",
                 cache_path: FilePath | None = None, dynamic_scale: bool = False,
                 holder=None, dataset_model=None, scene=None, _defer=False):
        self.scene = scene if isinstance(scene, Scene) else Scene(scene=scene)
        self.model: DatasetModel | None = None
        self.holder = None
        if holder is not None:
            from ..handle_blender_structs.dependent_props import valid_reload_object

            if not valid_reload_object(holder, self.scene.scene):
                raise ValueError("Expected a microscopy holder in the current scene")
            self.holder = MinObjectFactory(min_keys.HOLDER, obj=holder)
        elif dataset_model is None and not _defer:
            from .import_pipeline import _preserve_selection

            if dynamic_scale and cache_option != "IN_RAM":
                raise ValueError("Dynamic resolution requires IN_RAM storage")
            with _preserve_selection(bpy.context):
                self.holder = MinObjectFactory(min_keys.HOLDER)
                obj = self.holder.object
                obj.name = name
                obj["_MiN_cache_option"] = cache_option
                obj["_MiN_cache_path"] = str(cache_path or "")
                obj["_MiN_scale"] = "DYNAMIC" if dynamic_scale else "0"
                self.holder.ensure_gn()
                for kind in (min_keys.AXES, min_keys.SLICECUBE):
                    helper = MinObjectFactory(kind)
                    helper.object.parent = obj
                    helper.object.scale = (0, 0, 0)
        if dataset_model is not None:
            self.set_state(dataset_model)

    @classmethod
    def from_holder(cls, obj: bpy.types.Object, scene=None) -> "Dataset":
        if obj is None:
            raise ValueError("Expected a microscopy holder in the current scene")
        return cls(holder=obj, scene=scene)

    def _child_object(self, kind):
        """Resolve the current child, including changes made by other callers."""
        if self.holder is not None:
            for child in self.holder.object.children:
                modifier = get_min_gn(child)
                if modifier and kind.name.lower() in modifier.name.lower():
                    return child
        return None

    def _child(self, kind):
        child = self._child_object(kind)
        return MinObjectFactory(kind, obj=child) if child is not None else None

    @property
    def axes(self):
        return self._child(min_keys.AXES)

    @property
    def slicecube(self):
        return self._child(min_keys.SLICECUBE)

    @property
    def sources(self) -> Mapping[str, SourceModel]:
        """Source configuration supplied at import, empty on attached handles."""
        channels = self.model.channels if self.model is not None else ()
        return MappingProxyType({ch.name: ch for ch in channels})

    # Cache only the Python handles. Each resolves its current Blender child on access.
    @cached_property
    def volume(self) -> VolumeObject:
        return VolumeObject(dataset=self)

    @cached_property
    def surface(self) -> SurfaceObject:
        return SurfaceObject(dataset=self)

    @cached_property
    def labelmask(self) -> LabelmaskObject:
        return LabelmaskObject(dataset=self)

    def _create_representation(self, kind):
        obj = MinObjectFactory(kind)
        obj.object.parent = self.holder.object
        obj.set_holder(self.holder.object)

    def _source_model(self, source, name):
        """Validate a local input without preparing or publishing it."""
        from .import_pipeline import build_request
        from ..file_to_array.options import resolve_cache
        from ..io.artifacts import GeneratedImportsModel

        holder = self.holder.object
        if self.model is None and self.holder.DATASET_INPUT_SCALE in holder:
            raise ValueError("Adding a source requires the original import configuration")
        name = validate_channel_name(source.name if name is None else name)
        existing = self.sources.get(name)
        if existing is not None:
            if (existing.data.source, existing.data.ix, existing.data.dataset_resolution,
                    existing.data.affine) == (source.data.source, source.data.ix,
                                               source.data.dataset_resolution, source.data.affine):
                return self.model, existing
            raise ValueError(f"Another source is already named {name!r}")
        local = source.model_copy(update={
            "viz": source.viz.model_copy(update={"name": name}), "dataset_ix": None,
            "cache_path": "", "generated": GeneratedImportsModel(),
        })
        model = DatasetModel(
            channels=[*self.sources.values(), local], name=holder.name,
            cache_option=holder["_MiN_cache_option"], cache_path=holder["_MiN_cache_path"],
            dynamic_scale=holder["_MiN_scale"] == "DYNAMIC",
            slice_cube_mode=self.model.slice_cube_mode if self.model else "SHADER",
        )
        model = build_request(model).model
        resolve_cache(model)
        return model, model.channels[-1]

    def _place_sources(self, model):
        """Update physical placement only. No imports, data reads or shader edits."""
        if self.holder.DATASET_INPUT_SCALE not in self.holder.object:
            self.scene.resolve_auto_import_scale(model)
            self.holder.set_data(model)
            self.scene.update_dataset_scale(self, model)
            for helper in (self.axes, self.slicecube):
                helper.object.parent = None
                helper.set_settings(model)
                helper.object.parent = self.holder.object
            self.axes.set_holder(self.holder.object)
        else:
            shift = self._expand_bounds(model)
            self.holder.set_data(model)
            if any(shift):
                from .streams import stream_for_holder
                stream = stream_for_holder(self.holder.object)
                if stream:
                    stream.dataset_origin = model.dataset_origin_world
                for obj in (self.volume, self.surface, self.labelmask):
                    if obj.exists:
                        obj.shift_imports(shift)
        self.holder.store_reload_settings(model)
        self.model = model
        start, end = dataset_frame_bounds(model)
        scene = self.scene.scene
        if any("t" in ch.data.axes_order for ch in model.channels):
            scene.frame_start = min(scene.frame_start, start)
        scene.frame_end = max(scene.frame_end, end)

    def add_source(self, source: SourceModel, *, name: str | None = None) -> SourceModel:
        """Register a file source on this handle, without creating a representation."""
        model, local = self._source_model(source, name)
        if model is not self.model:
            self._place_sources(model)
        return local

    def set_state(self, dataset_model, update_data=True, update_settings=True, *, pending_stream=None):
        """Compatibility entry point for callers that already own this dataset."""
        from .import_pipeline import build_request, run_import

        request = build_request(dataset_model, holder=self.holder.object if self.holder else None,
                                update_data=update_data, update_settings=update_settings)
        run_import(request, dataset=self, pending_stream=pending_stream)

    def add_channel(self, channel: SourceModel) -> SourceModel:
        """Prepare and bind one source channel to this live dataset."""
        from .import_pipeline import build_channel_request, run_import

        request = build_channel_request(self, channel)
        run_import(request, dataset=self)
        return self.model.channels[request.channel_index]

    def update_dataset(self, dataset_model, update_data, update_settings, stream, *, channel_index=None):
        """Create or update this dataset's Blender objects and their node links.

        For a data update, prepare_data has already supplied file paths and
        metadata on the model or staged RAM samples on the stream. Bind those
        inputs to the import nodes, write RAM samples to the holder and attach
        the stream for future frames. Record reload settings after the update.

        A settings-only update keeps the existing data and stream. A data-only
        update preserves existing styling and initializes new representations.
        """
        # Keep the working wrappers only for this update, until new children
        # are parented and can be found through the holder.
        objects = {key: self._child(key) for key in min_keys if key != min_keys.HOLDER}
        objects[min_keys.HOLDER] = self.holder
        if self.holder and self.holder.DATASET_INPUT_SCALE not in self.holder.object:
            for kind in (min_keys.AXES, min_keys.SLICECUBE):
                objects[kind].object.parent = None
        slicecube = objects[min_keys.SLICECUBE]
        if self.holder is not None and not update_data:
            if update_settings:
                for kind in (min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK):
                    obj = objects[kind]
                    if obj is not None:
                        obj.set_settings(dataset_model)
                self._ensure_links(dataset_model, objects)
                self.holder.set_scene(self.scene.scene_model)
            return

        added = dataset_model.channels[channel_index] if channel_index is not None else None
        self.scene.resolve_auto_import_scale(dataset_model)
        if added is not None:
            shift = self._expand_bounds(dataset_model)

        required_objects = {min_keys.HOLDER, min_keys.AXES, min_keys.SLICECUBE}
        for ch in dataset_model.channels:
            if ch.viz.volume:
                required_objects.add(min_keys.VOLUME)
            if ch.viz.surface:
                required_objects.add(min_keys.SURFACE)
            if ch.viz.labelmask:
                required_objects.add(min_keys.LABELMASK)

        for min_key in min_keys:
            min_obj = objects[min_key]
            if min_key not in required_objects and min_obj is None:
                continue
            initialize = min_obj is None
            if min_obj is None:
                min_obj = objects[min_key] = MinObjectFactory(min_key)
                if min_key == min_keys.HOLDER:
                    self.holder = min_obj
            if added is not None and min_key in (min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK):
                # Full set_data also disables omitted imports. Only bind the new
                # channel here, preserving manual node links and shader settings.
                min_obj.bind_source(dataset_model, added, self.holder.object, slicecube.object, shift)
                continue
            min_obj.set_data(dataset_model)
            if update_settings or initialize:
                min_obj.set_settings(dataset_model)
            if min_key == min_keys.HOLDER:
                if update_settings or initialize:
                    self.scene.update_dataset_scale(self, dataset_model)
                if stream is not None:
                    stream.holder = min_obj.object
                min_obj.enable_packed_volume_data(stream is not None)
                if stream is not None:
                    stream.store_volume_data()
            elif not update_settings:
                # New representations still need their data links on data-only reloads.
                if initialize:
                    min_obj.object.parent = self.holder.object
                    min_obj.object.matrix_parent_inverse.identity()
                if min_key in (min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK):
                    min_obj.set_holder(self.holder.object)
                    if slicecube is not None:
                        for ch in dataset_model.channels:
                            slicer = min_obj.node_group.nodes.get("SLICE_CUBE_" + ch.identifier)
                            if slicer and slicer.inputs["Object"].default_value is None:
                                slicer.inputs["Object"].default_value = slicecube.object

        if update_settings:
            self._ensure_links(dataset_model, objects)
        if stream is not None:
            stream.attach(self)
        elif self.holder.object.get("_MiN_stream_id") is not None:
            from .streams import detach_stream
            detach_stream(self.holder.object)
            self.holder.object.pop("_MiN_stream_id", None)
        # Commit only after the data update succeeds, including modal exports.
        self.holder.store_reload_settings(dataset_model)
        self.model = dataset_model
        start_frame, end_frame = dataset_frame_bounds(dataset_model)
        if start_frame < self.scene.scene.frame_start and any("t" in ch.data.axes_order for ch in dataset_model.channels):
            self.scene.scene.frame_start = start_frame
        if end_frame > self.scene.scene.frame_end:
            self.scene.scene.frame_end = end_frame
        return

    def _expand_bounds(self, model):
        """Keep existing voxels fixed when a new source extends the holder bounds."""
        import numpy as np
        from mathutils import Vector

        old_min, _, previous = self.holder.dataset_intermediate_bbox
        bounds = model.intermediate_bbox
        shift = old_min - bounds[0]
        if np.any(shift):
            obj = self.holder.object
            obj.location -= obj.matrix_basis.to_3x3() @ Vector(shift)
            _, offset = self.scene.scene_model.import_placement(model.channels[0].data.unit, bounds)
            obj[self.holder.SCENE_IMPORT_OFFSET] = tuple(offset)
        for helper, factor, padding in ((self.axes, 1, 0), (self.slicecube, 0.5, 1e-5)):
            obj = helper.object
            if (np.allclose(obj.location, previous / 2)
                    and np.allclose(obj.scale, previous * factor + padding)):
                obj.location = bounds[2] / 2
                obj.scale = bounds[2] * factor + padding
            elif np.any(shift):
                obj.location += Vector(shift)
        return shift

    def _ensure_links(self, dataset_model, objects):
        if self.holder is None:
            return

        for min_key in (min_keys.AXES, min_keys.SLICECUBE, min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK):
            min_obj = objects[min_key]
            if min_obj is not None:
                min_obj.object.parent = self.holder.object
                min_obj.object.matrix_parent_inverse.identity()

        for key in (min_keys.AXES, min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK):
            min_obj = objects[key]
            if min_obj is not None:
                min_obj.set_holder(self.holder.object)

        slicecube = objects[min_keys.SLICECUBE]
        if slicecube is not None:
            for kind in (min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK):
                min_obj = objects[kind]
                if min_obj is None:
                    continue
                for ch in dataset_model.channels:
                    if getattr(ch.viz, min_obj.min_type.name.lower(), False):
                        min_obj.set_parent_and_slicer(self.holder.object, slicecube.object, ch)

        return
