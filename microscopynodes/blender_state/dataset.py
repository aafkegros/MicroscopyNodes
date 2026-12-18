import bpy

from ..blender_objects.factories import MinObjectFactory
from ..handle_blender_structs.keyframe_handling import dataset_frame_bounds
from ..handle_blender_structs.min_keys import min_keys
from ..handle_blender_structs.node_handling import get_min_gn
from ..io.generate import generate_local_files
from .scene import Scene


class Dataset():
    def __init__(self, holder=None, dataset_model=None, scene=None):
        self.scene = scene if isinstance(scene, Scene) else Scene(scene=scene)
        self.holder = None
        self.axes = None
        self.slicecube = None
        self.volume = None
        self.surface = None
        self.labelmask = None

        if holder is not None:
            from ..handle_blender_structs.dependent_props import valid_reload_object
            holder = holder if valid_reload_object(holder) else None
        if holder is not None:
            self.initialize_from_previous(holder)
        if dataset_model is not None:
            self.set_state(dataset_model)

    def initialize_from_previous(self, holder_obj):
        # TODO sets objects as MiN objects, right now it is just pointers to blender objects
        self.holder = MinObjectFactory(min_keys.HOLDER, obj=holder_obj)
        for child in holder_obj.children:
            min_gn = get_min_gn(child)
            if min_gn is None:
                continue
            key = next((k for k in min_keys if k.name.lower() in min_gn.name.lower()), None)
            if key:
                min_obj = MinObjectFactory(key, obj=child)
                setattr(self, key.name.lower(), min_obj)
        return

    def set_state(self, dataset_model, update_data=True, update_settings=True, *, pending_stream=None):
        if self.holder is not None and not update_data:
            if update_settings:
                for obj in (self.volume, self.surface, self.labelmask):
                    if obj is not None:
                        obj.set_settings(dataset_model)
                self.ensure_links_of_objects(dataset_model)
                self.holder.set_scene(self.scene.scene_model)
            return

        stream = None
        if dataset_model.cache_option == "IN_RAM":
            from .in_memory import StreamingDataset
            stream = pending_stream or StreamingDataset(bpy.context, dataset_model)
        elif not dataset_model.local_files_exist:
            generate_local_files(dataset_model)
        self.scene.resolve_auto_import_scale(dataset_model)

        required_objects = {min_keys.HOLDER, min_keys.AXES, min_keys.SLICECUBE}
        for ch in dataset_model.channels:
            if ch.viz.volume:
                required_objects.add(min_keys.VOLUME)
            if ch.viz.surface:
                required_objects.add(min_keys.SURFACE)
            if ch.viz.labelmask:
                required_objects.add(min_keys.LABELMASK)

        for min_key in min_keys:
            min_obj = getattr(self, min_key.name.lower())
            if min_key not in required_objects and min_obj is None:
                continue
            initialize = min_obj is None
            if min_obj is None:
                min_obj = MinObjectFactory(min_key)
                setattr(self, min_key.name.lower(), min_obj)
            min_obj.set_data(dataset_model)
            if update_settings or initialize:
                min_obj.set_settings(dataset_model)
            if min_key == min_keys.HOLDER:
                if update_settings or initialize:
                    self.scene.update_dataset_scale(self, dataset_model)
                if stream is not None:
                    stream.holder = min_obj.object
                    if pending_stream is None:
                        bpy.context.view_layer.update()
                        stream.refresh(interactive=False)
                min_obj.enable_packed_volume_data(stream is not None)
                if stream is not None:
                    stream.store_volume_data()
                if not initialize:
                    from .streams import detach_stream
                    detach_stream(min_obj.object, replacing=stream is not None)
            elif not update_settings:
                # New representations still need their data links on data-only reloads.
                if initialize:
                    min_obj.object.parent = self.holder.object
                    min_obj.object.matrix_parent_inverse.identity()
                if min_key in (min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK):
                    min_obj.set_holder(self.holder.object)
                    if self.slicecube is not None:
                        for ch in dataset_model.channels:
                            slicer = min_obj.node_group.nodes.get("SLICE_CUBE_" + ch.identifier)
                            if slicer and slicer.inputs["Object"].default_value is None:
                                slicer.inputs["Object"].default_value = self.slicecube.object

        if update_settings:
            self.ensure_links_of_objects(dataset_model)
        if stream is not None:
            stream.attach(self)
        # Commit only after the data update succeeds, including modal exports.
        self.holder.store_reload_settings(dataset_model)
        start_frame, end_frame = dataset_frame_bounds(dataset_model)
        if start_frame < self.scene.scene.frame_start and any("t" in ch.data.axes_order for ch in dataset_model.channels):
            self.scene.scene.frame_start = start_frame
        if end_frame > self.scene.scene.frame_end:
            self.scene.scene.frame_end = end_frame
        bpy.context.scene.MiN_reload = self.holder.object
        return

    def ensure_links_of_objects(self, dataset_model):
        if self.holder is None:
            return

        for min_key in (min_keys.AXES, min_keys.SLICECUBE, min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK):
            min_obj = getattr(self, min_key.name.lower())
            if min_obj is not None:
                min_obj.object.parent = self.holder.object
                min_obj.object.matrix_parent_inverse.identity()

        for min_obj in (self.axes, self.volume, self.surface, self.labelmask):
            if min_obj is not None:
                min_obj.set_holder(self.holder.object)

        if self.slicecube is not None:
            for min_obj in (self.volume, self.surface, self.labelmask):
                if min_obj is None:
                    continue
                for ch in dataset_model.channels:
                    if getattr(ch.viz, min_obj.min_type.name.lower(), False):
                        min_obj.set_parent_and_slicer(self.holder.object, self.slicecube.object, ch)

        return
