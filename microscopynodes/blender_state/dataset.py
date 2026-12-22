from collections.abc import Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from functools import cached_property

import bpy

from ..blender_objects import recipes
from ..blender_objects.channels import MeshChannel, VolumeChannel
from ..blender_objects.factories import MinObjectFactory
from ..blender_objects.holder import Holder
from ..blender_objects.multichannel import MultiChannelObject, local_name, modifier_name
from ..blender_objects.axes import Axes
from ..blender_objects.slice_cube import SliceCubeObject
from ..data_model import DatasetModel, CacheOption, ChannelModel, ChannelVizModel, SourceModel, FilePath
from ..handle_blender_structs.keyframe_handling import dataset_frame_bounds
from ..handle_blender_structs.min_keys import min_keys
from ..handle_blender_structs.node_handling import get_min_gn
from ..nodes.geometry import affine, builders as geometry
from .scene import Scene
from .sources import Import, source_id, wrap_import


class _Objects(Mapping[str, MultiChannelObject[VolumeChannel] | MultiChannelObject[MeshChannel]]):
    """Resolve current holder children by dataset-local modifier name."""

    def __init__(self, dataset: "Dataset"):
        self.dataset = dataset

    def __iter__(self) -> Iterator[str]:
        # Visit default objects in volume, surface, label order.
        children = self.dataset._objects_by_name()
        for name in recipes.DEFAULT_NAMES:
            if name in children:
                yield name
        yield from (name for name in children if name not in recipes.DEFAULT_NAMES)

    def __len__(self) -> int:
        return len(self.dataset._objects_by_name())

    def __getitem__(self, name: str) -> MultiChannelObject[VolumeChannel] | MultiChannelObject[MeshChannel]:
        child = self.dataset._objects_by_name().get(name)
        if child is None:
            raise KeyError(name)
        if name in recipes.DEFAULT_NAMES:
            return getattr(self.dataset, name)
        return MultiChannelObject._wrap(self.dataset, child)


class Dataset:
    """Wrap the Blender objects belonging to one microscopy holder.

    Inputs describe an import operation. The holder and its node trees own
    the resulting bindings, including changes made through other handles.
    """

    scene: Scene
    holder: Holder

    def __init__(self, name: str = "Microscopy Dataset", *, cache_option: CacheOption = "IN_RAM",
                 cache_path: FilePath | None = None, dynamic_scale: bool = False) -> None:
        """Create an empty holder in the current scene. Use load() for a configured model."""
        from .import_pipeline import _preserve_selection

        if dynamic_scale and cache_option != "IN_RAM":
            raise ValueError("Dynamic resolution requires IN_RAM storage")
        self.scene = Scene.current()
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

    @classmethod
    def from_holder(cls, obj: bpy.types.Object) -> "Dataset":
        """Attach to a microscopy holder in the current scene without importing data."""
        if obj is None:
            raise ValueError("Expected a microscopy holder in the current scene")
        return cls._from_scene(bpy.context.scene, obj)

    @classmethod
    def _from_scene(cls, scene, holder=None):
        """Attach a holder or create one for an already prepared batch."""
        from ..handle_blender_structs.dependent_props import valid_reload_object

        if holder is not None and not valid_reload_object(holder, scene):
            raise ValueError("Expected a microscopy holder in the current scene")
        ds = cls.__new__(cls)
        ds.scene = Scene(scene)
        ds.holder = Holder(holder)
        return ds

    def _child_object(self, kind):
        """Resolve the current child, including changes made by other callers."""
        for child in self.holder.object.children:
            modifier = get_min_gn(child)
            if modifier and local_name(child) is None and kind.name.lower() in modifier.name.lower():
                return child
        return None

    def _child(self, kind):
        child = self._child_object(kind)
        return MinObjectFactory(kind, obj=child) if child is not None else None

    @property
    def axes(self) -> Axes | None:
        """The current axes helper, if present."""
        return self._child(min_keys.AXES)

    @property
    def slicecube(self) -> SliceCubeObject | None:
        """The current clipping cube, if present."""
        return self._child(min_keys.SLICECUBE)

    def _imports(self) -> Iterator[bpy.types.GeometryNodeGroup]:
        for obj in self.objects.values():
            yield from obj._import_nodes()

    def _bound_imports(self, key: str) -> Iterator[bpy.types.GeometryNodeGroup]:
        return (n for n in self._imports() if source_id(n) == key and not n.get("_MiN_unloaded"))

    def _source_names(self) -> set[str]:
        return {node.label for node in self._imports() if not node.get("_MiN_unloaded")}

    def _objects_by_name(self) -> dict[str, bpy.types.Object]:
        children: dict[str, bpy.types.Object] = {}
        for child in self.holder.object.children:
            name = local_name(child)
            if name is None:
                continue
            if name in children:
                raise ValueError(f"Duplicate dataset-local name {name!r} on {children[name].name!r} "
                                 f"and {child.name!r}. Rename one Microscopy Nodes modifier.")
            children[name] = child
        return children

    @cached_property
    def objects(self) -> Mapping[str, MultiChannelObject[VolumeChannel] | MultiChannelObject[MeshChannel]]:
        """Live volume and mesh objects keyed by the name in each managed modifier."""
        return _Objects(self)

    def mesh(self, name: str) -> AbstractContextManager[MultiChannelObject[MeshChannel]]:
        """Edit a named mesh, creating its empty bundle on first use."""
        return self._named_object(name, volume=False)

    @contextmanager
    def _named_object(self, name: str, *, volume: bool):
        from .import_pipeline import _preserve_selection

        modifier_name(name)
        obj = getattr(self, name) if name in recipes.DEFAULT_NAMES else self.objects.get(name)
        if obj is None:
            with _preserve_selection(bpy.context):
                obj = MultiChannelObject._wrap(self)
                obj._init_obj(name=name, volume=volume)
        elif obj.is_volume != volume:
            expected = "volume" if volume else "mesh"
            raise TypeError(f"Object {name!r} is not a {expected}")
        with obj.edit() as active:
            yield active

    # Cache only the Python handles. Each resolves its current Blender child on access.
    @cached_property
    def volume(self) -> MultiChannelObject[VolumeChannel]:
        """Lazy handle for the named volume graph. Call it to edit the tree."""
        return MultiChannelObject._wrap(self, name="volume", volume=True)

    @cached_property
    def surface(self) -> MultiChannelObject[MeshChannel]:
        """Lazy handle for the named surface graph. Call it to edit the tree."""
        return MultiChannelObject._wrap(self, name="surface")

    @cached_property
    def labelmask(self) -> MultiChannelObject[MeshChannel]:
        """Lazy handle for the named labelmask graph. Call it to edit the tree."""
        return MultiChannelObject._wrap(self, name="labelmask")

    def _extend_placement(self, model):
        bounds = self.holder.extended_bounds(model)
        shift = self.holder.dataset_intermediate_bbox[0] - bounds[0]
        if any(shift):
            # Validate every transform before moving the holder or any of its children.
            affine.write_all(
                (node, affine.translated(affine.read(node), shift))
                for node in self._imports() if not node.get("_MiN_unloaded")
            )
        self._expand_bounds(model, bounds, shift)
        self.holder.set_data(model, bounds=bounds)
        if any(shift):
            from .streams import stream_for_holder
            stream = stream_for_holder(self.holder.object)
            if stream:
                stream.dataset_origin = -bounds[0]

    def _initialize_placement(self, model, update_settings):
        self.scene._resolve_auto_import_scale(model)
        self.holder.set_data(model)
        if update_settings:
            self.holder.set_settings(model)
            self.scene._update_dataset_scale(self, model)
        for kind in (min_keys.AXES, min_keys.SLICECUBE):
            helper = self._child(kind)
            if helper is not None and not update_settings:
                continue
            if helper is None:
                helper = MinObjectFactory(kind)
            helper.object.parent = None
            helper.set_settings(model)
            helper.object.parent = self.holder.object
            helper.object.matrix_parent_inverse.identity()
            if kind == min_keys.AXES:
                helper._set_holder(self.holder.object)

    def _extend_timeline(self, model):
        start, end = dataset_frame_bounds(model)
        scene = self.scene.scene
        if any("t" in ch.data.axes_order for ch in model.channels):
            scene.frame_start = min(scene.frame_start, start)
        scene.frame_end = max(scene.frame_end, end)

    def update(self, model: DatasetModel, *, update_data: bool = True, update_settings: bool = True) -> None:
        """Refresh default recipes, preserving independent inputs and their graphs."""
        from .import_pipeline import build_request, run_import

        request = build_request(model, holder=self.holder.object,
                                update_data=update_data, update_settings=update_settings)
        run_import(request, dataset=self)

    def import_channel(self, channel: SourceModel | ChannelModel, *, viz: ChannelVizModel | None = None) -> Import:
        """Import one source using the default representation builders.

        Pass a `SourceModel` with optional `viz` or a complete `ChannelModel`.
        Returns the first enabled import node in volume, surface, label mask order.
        Use `MultiChannelObject.add_channel` to connect an existing grid or mesh instead.
        """
        if viz is not None:
            if isinstance(channel, ChannelModel):
                raise TypeError("Pass viz with a SourceModel or configure the ChannelModel directly")
            channel = ChannelModel(source=channel, viz=viz)
        return self.import_channels([channel])[0]

    def import_channels(self, channels: Iterable[SourceModel | ChannelModel]) -> list[Import]:
        """Import a batch of sources with the dataset's storage and default representations.

        Returns one import node per input in order, selecting the first enabled
        representation in volume, surface, label mask order. Existing graphs are retained.
        """
        from .import_pipeline import build_channels_request, run_import

        request = build_channels_request(self, channels)
        run_import(request, dataset=self)
        # Return the first enabled recipe's actual node for each request in input order.
        result = []
        for item, viz in zip(request.model.channels, request.visualization, strict=True):
            obj = self.volume if viz.volume else self.surface if viz.surface else self.labelmask
            result.append(wrap_import(obj._import_node(item)))
        return result

    def _apply_batch(self, dataset_model, visualization, *, slice_cube_mode, update_data,
                       update_settings, stream, append=False, targets=(), independent=(), converted=None):
        """Create or update this dataset's Blender objects and their node links.

        For a data update, prepare_data has already supplied file paths and
        metadata on the model or staged RAM samples on the stream. Bind those
        inputs to the import nodes, write RAM samples to the holder and attach
        the stream for future frames. Record reload settings after the update.

        Explicit targets are already wired by a script. Bind them directly
        without constructing default channels or applying visualization.
        A settings-only update keeps the existing data and stream. A data-only
        update preserves existing styling and initializes new representations.
        """
        if not update_data:
            objects = (self.volume, self.surface, self.labelmask)
            channels = list(zip(dataset_model.channels, visualization, strict=True))
            if update_settings:
                for obj in objects:
                    if obj.exists:
                        recipes.update_settings(obj, dataset_model, channels)
                self._ensure_links(channels, objects, slice_cube_mode == "GEOMETRY")
                self.holder.set_scene(self.scene.scene_model)
            return

        # Do not move a holder or publish RAM samples before detecting protected inputs.
        if targets:
            for node in targets:
                affine.check_writable(node)
        elif not append:
            products = {item.identifier: item.products for item in dataset_model.channels}
            for node in recipes.dataset_imports(self):
                kind = "grid" if "Grid" in node.outputs else "label_mesh"
                product = products.get(source_id(node), {}).get(kind)
                if product is not None and product.constructors:
                    affine.check_writable(node)
        extending = (append or bool(independent)) and self.holder.DATASET_INPUT_SCALE in self.holder.object
        if extending:
            self._extend_placement(dataset_model)
        else:
            update_settings = update_settings or append
            self._initialize_placement(dataset_model, update_settings)

        origin = -self.holder.dataset_intermediate_bbox[0]
        self.holder.enable_packed_volume_data(stream is not None)
        if stream is not None:
            stream.holder = self.holder.object
            stream.dataset_origin = origin
            stream.store_volume_data()

        if targets:
            for node, source in zip(targets, dataset_model.channels, strict=True):
                if not geometry.bind_import(node, source, self.holder.object, origin):
                    raise ValueError(f"No prepared data for import {source.name!r}")
                node["_MiN_source_id"] = source.identifier
        else:
            self._apply_recipes(dataset_model, visualization, slice_cube_mode, origin,
                                append=append, update_settings=update_settings)

        if converted:
            for node in independent:
                if source := converted.get(source_id(node)):
                    geometry.bind_grid_data(node, source.products["grid"])
        if stream is not None:
            stream.attach(self)
        elif self.holder.object.get("_MiN_stream_id") is not None:
            from .streams import detach_stream
            detach_stream(self.holder.object)
            self.holder.object.pop("_MiN_stream_id", None)
        # Commit only after the data update succeeds, including modal exports.
        if not append or not extending:
            self.holder.store_reload_settings(dataset_model)
        self._extend_timeline(dataset_model)

    def _apply_recipes(self, dataset_model, visualization, slice_cube_mode, origin, *, append, update_settings):
        channels = list(zip(dataset_model.channels, visualization, strict=True))
        cube = self.slicecube
        for obj in (self.volume, self.surface, self.labelmask):
            initialize = not obj.exists
            selected = [(item, viz) for item, viz in channels if getattr(viz, obj.local_name)]
            if not selected and (append or initialize):
                continue
            if initialize:
                obj._init_obj()
            recipes.add_channels(obj, dataset_model, selected, slice_cube_mode, self.holder, origin,
                                 cube.object if cube else None, append=append,
                                 update_settings=update_settings, initialize=initialize)

        if not append:
            for name, obj in self.objects.items():
                if name not in recipes.DEFAULT_NAMES:
                    recipes.refresh_imports(obj, dataset_model, self.holder, origin)

    def _expand_bounds(self, model, bounds, shift):
        """Keep existing voxels fixed when a new source extends the holder bounds."""
        import numpy as np
        from mathutils import Vector

        _, _, previous = self.holder.dataset_intermediate_bbox
        if np.any(shift):
            obj = self.holder.object
            obj.location -= obj.matrix_basis.to_3x3() @ Vector(shift)
            _, offset = self.scene.scene_model.import_placement(model.channels[0].data.unit, bounds)
            obj[self.holder.SCENE_IMPORT_OFFSET] = tuple(offset)
        for helper, factor, padding in ((self.axes, 1, 0), (self.slicecube, 0.5, 1e-5)):
            if helper is None:
                continue
            obj = helper.object
            if (np.allclose(obj.location, previous / 2)
                    and np.allclose(obj.scale, previous * factor + padding)):
                obj.location = bounds[2] / 2
                obj.scale = bounds[2] * factor + padding
            elif np.any(shift):
                obj.location += Vector(shift)

    def _ensure_links(self, channels, objects, geometry_mode):
        axes, slicecube = self.axes, self.slicecube
        for obj in (axes, slicecube, *objects):
            if obj is None or not obj.exists:
                continue
            obj.object.parent = self.holder.object
            obj.object.matrix_parent_inverse.identity()
            if not isinstance(obj, SliceCubeObject):
                obj._set_holder(self.holder.object)

        if slicecube is not None:
            for obj in objects:
                if not obj.exists:
                    continue
                for ch, viz in channels:
                    if getattr(viz, obj.local_name):
                        recipes.set_parent_and_slicer(obj, self.holder.object, slicecube.object, ch, geometry_mode)
