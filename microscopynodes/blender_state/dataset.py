from collections.abc import Mapping
from types import MappingProxyType

import bpy

from ..blender_objects.channels import MissingRepresentation
from ..blender_objects.factories import MinObjectFactory
from ..data_model import ChannelModel, DatasetModel
from ..handle_blender_structs.keyframe_handling import dataset_frame_bounds
from ..handle_blender_structs.min_keys import min_keys
from ..handle_blender_structs.node_handling import get_min_gn
from .scene import Scene


class Dataset:
    """Wrap the Blender objects belonging to one microscopy holder.

    A load keeps its input configuration for incremental imports. Attaching
    to a holder needs only Blender objects and never reconstructs that model.
    """

    def __init__(self, holder=None, dataset_model=None, scene=None):
        self.scene = scene if isinstance(scene, Scene) else Scene(scene=scene)
        self.model: DatasetModel | None = None
        self.holder = None
        if holder is not None:
            from ..handle_blender_structs.dependent_props import valid_reload_object

            if not valid_reload_object(holder, self.scene.scene):
                raise ValueError("Expected a microscopy holder in the current scene")
            self.holder = MinObjectFactory(min_keys.HOLDER, obj=holder)
        if dataset_model is not None:
            self.set_state(dataset_model)

    @classmethod
    def from_holder(cls, obj: bpy.types.Object, scene=None) -> "Dataset":
        if obj is None:
            raise ValueError("Expected a microscopy holder in the current scene")
        return cls(holder=obj, scene=scene)

    def _child(self, kind):
        """Resolve the current child, including changes made by other callers."""
        if self.holder is not None:
            for child in self.holder.object.children:
                modifier = get_min_gn(child)
                if modifier and kind.name.lower() in modifier.name.lower():
                    return MinObjectFactory(kind, obj=child)
        return None

    @property
    def axes(self):
        return self._child(min_keys.AXES)

    @property
    def slicecube(self):
        return self._child(min_keys.SLICECUBE)

    @property
    def channels(self) -> Mapping[str, ChannelModel]:
        """Source configuration supplied at import, empty on attached handles."""
        channels = self.model.channels if self.model is not None else ()
        return MappingProxyType({ch.name: ch for ch in channels})

    @property
    def volume(self):
        return self._representation(min_keys.VOLUME)

    @property
    def surface(self):
        return self._representation(min_keys.SURFACE)

    @property
    def labelmask(self):
        return self._representation(min_keys.LABELMASK)

    def _representation(self, kind):
        obj = self._child(kind)
        if obj is None:
            return MissingRepresentation(kind.name.lower())
        obj.dataset = self
        return obj

    def set_state(self, dataset_model, update_data=True, update_settings=True, *, pending_stream=None):
        """Compatibility entry point for callers that already own this dataset."""
        from .import_pipeline import build_request, run_import

        request = build_request(dataset_model, holder=self.holder.object if self.holder else None,
                                update_data=update_data, update_settings=update_settings)
        run_import(request, dataset=self, pending_stream=pending_stream)

    def add_channel(self, channel: ChannelModel) -> ChannelModel:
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
                min_obj.add_channel(dataset_model, added, self.holder.object, slicecube.object, shift)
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
