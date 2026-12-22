"""One live Blender wrapper for grid and mesh channel bundles."""
from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import replace
from os import PathLike
from typing import Generic, Self, TypeVar, cast, overload

import bpy
from nodebpy.builder import BundleSocket, FloatSocketGrid, GeometrySocket
from databpy import BlenderObject
from databpy.addon import get_uuid
from databpy.errors import LinkedObjectError

from ..blender_state.sources import Import, Sources
from ..data_model import (
    Affine, FilePath, Image, MeshShader, PixelSize, Resolution, SourceModel, VolumeShader,
    default_colormap, unique_channel_name, validate_channel_name,
)
from ..handle_blender_structs.node_handling import (
    channel_frame,
    get_min_gn,
)
from ..handle_blender_structs.min_keys import min_keys
from ..nodes.geometry import ImportMicroscopyVolume, builders as geometry
from ..nodes.shader import builders as shaders
from .base import MiNObject
from .channel_inputs import sort_panels
from .channels import MeshChannel, VolumeChannel, associated_input, find_import_node
from .editing import _EditSession, _edit_representation


from ..blender_state import dataset as _dataset

ChannelT = TypeVar("ChannelT", MeshChannel, VolumeChannel)


_PREFIX = "[Microscopy Nodes "


def modifier_name(name: str) -> str:
    """Encode the local key without letting Blender silently truncate it."""
    if not isinstance(name, str) or not name.strip() or "\x00" in name:
        raise ValueError("A multichannel object needs a name")
    label = f"{_PREFIX}{name}]"
    if len(label.encode("utf-8")) > 63:
        raise ValueError("The dataset-local name is too long for a Blender modifier")
    return label


def local_name(obj: bpy.types.Object) -> str | None:
    """Read the dataset-local key from a managed child's modifier."""
    modifier = get_min_gn(obj)
    if modifier is None or modifier.type != "NODES" or modifier.node_group is None:
        return None
    label = modifier.name
    if not label.startswith(_PREFIX) or not label.endswith("]"):
        return None
    name = label[len(_PREFIX):-1]
    if name in {"holder", "slicecube", "axes"} and "Channel Bundle" not in modifier.node_group.nodes:
        return None
    return name or None


class MultiChannelObject(MiNObject, Generic[ChannelT]):
    """Wrap a holder child, resolving its object, sockets and material from Blender."""
    min_type = min_keys.MULTICHANNEL
    dataset: _dataset.Dataset
    _session: _EditSession | None = None

    @property
    def _editing(self) -> _EditSession:
        if self._session is None:
            if self._selector is None:
                raise RuntimeError("Use 'with obj.edit()' to edit this named graph")
            raise RuntimeError(f"Use 'with ds.{self._selector}()' to edit this graph")
        return self._session

    def edit(self) -> AbstractContextManager[Self]:
        """Edit this graph in place and bind new imports on successful exit."""
        return _edit_representation(self)

    @overload
    def __call__(self) -> AbstractContextManager[Self]: ...

    @overload
    def __call__(
        self: MultiChannelObject[VolumeChannel], name: str,
    ) -> AbstractContextManager[MultiChannelObject[VolumeChannel]]: ...

    def __call__(self, name: str | None = None) -> AbstractContextManager:
        """Edit this tree, or use ds.volume(name) to open another volume."""
        if name is None:
            return self.edit()
        if not self.is_volume:
            raise TypeError("Use ds.volume(name) or ds.mesh(name) to edit a named object")
        return self.dataset._named_object(name, volume=True)

    def read_grid(self, channel: VolumeChannel) -> FloatSocketGrid:
        """Read a processed volume channel, using a named grid across trees."""
        return self._editing.read_grid(channel)

    def __init__(self, obj: bpy.types.Object) -> None:
        """Wrap an existing managed child. Create graphs through Dataset.volume or Dataset.mesh."""
        if local_name(obj) is None:
            raise ValueError("Expected a managed volume or mesh")
        self.dataset = _dataset.Dataset.from_holder(obj.parent)
        self._selector: str | None = None
        self._volume_on_create = False
        BlenderObject.__init__(self, obj)

    @classmethod
    def _wrap(cls, dataset, obj=None, *, name=None, volume=False):
        handle = cls.__new__(cls)
        handle.dataset = dataset
        handle._selector = name
        handle._volume_on_create = volume
        BlenderObject.__init__(handle, obj)
        return handle

    @property
    def exists(self) -> bool:
        if self._selector is not None:
            return self.dataset._objects_by_name().get(self._selector) is not None
        try:
            self.object
        except (LinkedObjectError, ReferenceError):
            return False
        return True

    @MiNObject.object.getter  # type: ignore[attr-defined]  # Retain databpy’s setter.
    def object(self) -> bpy.types.Object:
        if self._selector is None:
            child = super().object
            holder = self.dataset.holder
            if holder is None or child.parent != holder.object or local_name(child) is None:
                raise ReferenceError("This object is no longer a multichannel child of the dataset")
            return child
        child = self.dataset._objects_by_name().get(self._selector)
        if child is None:
            raise RuntimeError(f"This dataset has no {self._selector} representation")
        if get_uuid(child) != self.uuid:
            BlenderObject.__init__(self, child)
        return child

    @property
    def local_name(self) -> str:
        """The modifier key used by the dataset, independent of the object display name."""
        if self._selector is not None:
            return self._selector
        name = local_name(self.object)
        if name is None:
            raise ReferenceError("Object has no managed channel modifier")
        return name

    @property
    def material(self) -> bpy.types.Material:
        return self.object.data.materials[0]

    @property
    def node_tree(self) -> bpy.types.GeometryNodeTree:
        return self.node_group

    @property
    def bundle_socket(self) -> BundleSocket:
        """The Geometry Nodes output socket carrying all channels together."""
        return BundleSocket(self.node_tree.nodes["Channel Bundle"].outputs["Bundle"])

    @property
    def channels(self) -> Mapping[str, ChannelT]:
        """Live visualization channels by name, including derived grids and meshes."""
        return _Channels(self)

    def sort_channel_inputs(self) -> None:
        """Match modifier panels to current channel names and bundle order."""
        sort_panels(self)

    @property
    def is_volume(self) -> bool:
        """Use the Blender object type for an existing tree, including after replacement."""
        return self.object.type == "VOLUME" if self.exists else self._volume_on_create

    def _gn_frame(self):
        bundle = self.node_tree.nodes.get("Channel Bundle")
        if bundle and bundle.parent:
            return bundle.parent
        return channel_frame(self.node_tree, "[Multichannel Frame]", self.local_name, (0.48, 0.55, 0.56))

    def _set_holder(self, holder):
        for node in self.node_group.nodes:
            if not (node.name == "Join" or "_MiN_source_id" in node
                    or node.name.startswith(("IMPORT_ch_id", "SLICE_CUBE_ch_id"))):
                continue
            if node.inputs.get("Holder") is not None and not node.inputs["Holder"].is_linked:
                node.inputs["Holder"].default_value = holder
                node.inputs["Holder"].hide_value = False
                node.inputs["Holder"].hide = True

    def _ensure_channel_capacity(self, count: int) -> None:
        if not self.exists:
            return
        for mat in self.object.data.materials:
            if mat and mat.use_nodes and mat.node_tree:
                shaders.ensure_capacity(mat.node_tree, count)

    def _init_obj(self, *, name: str | None = None, volume: bool = False):
        if self._selector is not None:
            name, volume = self._selector, self._volume_on_create
        if name is None:
            raise ReferenceError("This named object no longer belongs to the dataset")
        label = modifier_name(name)
        if volume:
            bpy.ops.object.volume_add(align='WORLD', location=(0, 0, 0), scale=(1, 1, 1))
        else:
            bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.view_layer.objects.active
        obj.name = name
        obj.parent = self.dataset.holder.object
        # The databpy setter would copy a previous occupant’s UUID onto this child.
        BlenderObject.__init__(self, obj)
        node_group = bpy.data.node_groups.new(obj.name, 'GeometryNodeTree')
        bpy.ops.object.modifier_add(type='NODES')
        obj.modifiers[-1].node_group = node_group
        obj.modifiers[-1].name = label
        frame = channel_frame(node_group, "[Multichannel Frame]", name, (0.48, 0.55, 0.56))
        geometry.initialize(node_group, frame)
        self._set_holder(self.dataset.holder.object)
        for dim in range(3):
            obj.lock_location[dim] = True
            obj.lock_rotation[dim] = True
            obj.lock_scale[dim] = True
        return obj

    def _add_material(self, *, count=10):
        if len(self.object.data.materials) > 0 and self.object.data.materials[0] is not None:
            mat = self.object.data.materials[0]
        else:
            mat = bpy.data.materials.new(self._material_name())
            self._ensure_material_slot(mat)
            mat.use_nodes = True
            tree = mat.node_tree
            tree.nodes.clear()
            frame = channel_frame(tree, "[Multichannel Shader Frame]", self.local_name, (0.48, 0.55, 0.56))
            shaders.initialize(tree, frame, count=count, volume=self.is_volume)
        set_material = self.node_group.nodes.get("Set Material")
        if set_material is not None and set_material.inputs.get("Material").default_value is None:
            set_material.inputs.get("Material").default_value = mat
        return mat

    @property
    def sources(self) -> Mapping[str, Import]:
        """Typed imports in this tree, including pending instances and imports without outputs."""
        return Sources(self)

    def _import_nodes(self) -> Iterator[bpy.types.GeometryNodeGroup]:
        return (node for node in self.node_group.nodes
                if "_MiN_source_id" in node or node.name.startswith("IMPORT_ch_id"))

    def _import_node(self, ch):
        return find_import_node(self.node_group, ch.identifier)

    def _material_name(self):
        owner = self.object.parent or self.object
        return f"{owner.name} {self.local_name}"

    def _create_import(self, ch, *, mesh=False):
        return geometry.create_import(self.node_tree, self._gn_frame(), name=ch.name,
                                      identifier=ch.identifier, mesh=mesh)

    @overload
    def import_grid(
        self, source: SourceModel, *, name: str | None = None, resolution: Resolution | None = None,
    ) -> ImportMicroscopyVolume: ...

    @overload
    def import_grid(
        self, source: FilePath, *, channel: int = 0, name: str | None = None,
        axes_order: str | None = None, resolution: Resolution | None = None,
    ) -> ImportMicroscopyVolume: ...

    @overload
    def import_grid(
        self, source: Image, *, channel: int = 0, name: str | None = None,
        axes_order: str | None = None, resolution: Resolution | None = None,
        pixel_size: PixelSize | None = None,
        affine: Affine | None = None, scale: Sequence[float] | None = None,
        translate: Sequence[float] | None = None, unit: str | float = "µm",
    ) -> ImportMicroscopyVolume: ...

    def import_grid(
        self, source: SourceModel | FilePath | Image, *, channel: int | None = None,
        name: str | None = None, axes_order: str | None = None, resolution: Resolution | None = None,
        pixel_size: PixelSize | None = None, affine: Affine | None = None,
        scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
        unit: str | float | None = None,
    ) -> ImportMicroscopyVolume:
        """Create an import node in the active tree and return its typed wrapper.

        In RAM, `None` and `"dynamic"` select adaptive sampling for this node. An integer
        fixes the zero-based file level, even on a dynamic dataset. File caches require
        a fixed level and use the source level when omitted.

        Arrays have one level (0). Set their spacing in XYZ with `pixel_size` or `affine`,
        or in spatial array order with `scale` and `translate`. A configured `SourceModel`
        can be sampled dynamically or pinned to its own `dataset_resolution`.
        """
        session = self._editing
        if resolution is not None and resolution != "dynamic" and type(resolution) is not int:
            raise ValueError("Expected a zero-based resolution or 'dynamic'")
        level = resolution if isinstance(resolution, int) else None
        calibrated = any(v is not None for v in (pixel_size, affine, scale, translate, unit))
        index = 0 if channel is None else channel
        if isinstance(source, SourceModel):
            if calibrated or channel is not None or axes_order is not None:
                raise TypeError("Only name and resolution can be supplied with a SourceModel")
            if level is not None and level != source.dataset_resolution:
                raise ValueError("Pass a file path to select a different SourceModel resolution")
            model = source
        elif isinstance(source, (Import, bpy.types.Node)):
            raise TypeError("Pass a file, array or SourceModel. Use an existing import's .o.grid directly.")
        elif isinstance(source, (str, PathLike)):
            if calibrated:
                raise TypeError("File sources use the reader's calibration")
            model = SourceModel.from_file(source, channel=index, axes_order=axes_order, resolution=level)
        else:
            if level not in (None, 0):
                raise TypeError("An array has only resolution 0")
            if scale is not None or translate is not None:
                from ..api.adapters import spatial_affine
                from ..file_to_array.arrays import array_axes

                if pixel_size is not None or affine is not None:
                    raise ValueError("Use scale and translate separately from pixel_size or affine")
                affine = spatial_affine(array_axes(source, axes_order), scale, translate)
            model = SourceModel.from_array(source, channel=index, axes_order=axes_order,
                                           pixel_size=pixel_size, affine=affine, unit="µm" if unit is None else unit)
        return session.import_grid(model, name, resolution)

    @overload
    def add_channel(self: MultiChannelObject[VolumeChannel], name: str, *, grid: FloatSocketGrid,
                    shader: VolumeShader | None = None) -> VolumeChannel: ...

    @overload
    def add_channel(self: MultiChannelObject[MeshChannel], name: str, *, mesh: GeometrySocket,
                    shader: MeshShader | None = None) -> MeshChannel: ...

    def add_channel(self, name: str, *, grid: FloatSocketGrid | None = None, mesh: GeometrySocket | None = None,
                    shader: VolumeShader | MeshShader | None = None) -> VolumeChannel | MeshChannel:
        """Connect a grid or mesh to the bundle and add its shader to the shared material."""
        socket = self._channel_socket(grid, mesh, shader)
        self._editing  # A script must open the graph before adding an output.
        return self._add_channel(name, socket, shader)

    @overload
    def replace_channel(self: MultiChannelObject[VolumeChannel], name: str, *, grid: FloatSocketGrid,
                        shader: VolumeShader | None = None) -> VolumeChannel: ...

    @overload
    def replace_channel(self: MultiChannelObject[MeshChannel], name: str, *, mesh: GeometrySocket,
                        shader: MeshShader | None = None) -> MeshChannel: ...

    def replace_channel(self, name: str, *, grid: FloatSocketGrid | None = None, mesh: GeometrySocket | None = None,
                        shader: VolumeShader | MeshShader | None = None) -> VolumeChannel | MeshChannel:
        """Keep the live channel identity, shader slot and controls when rewiring."""
        session = self._editing
        return session.replace(name, self._channel_socket(grid, mesh, shader), shader)

    def _channel_socket(self, grid, mesh, shader):
        volume = self.is_volume
        value = grid if volume else mesh
        if volume and mesh is not None:
            raise TypeError("Use grid= for a volume")
        if not volume and grid is not None:
            raise TypeError("Use mesh= for a mesh object")
        expected = FloatSocketGrid if volume else GeometrySocket
        if shader is not None and not isinstance(shader, VolumeShader if volume else MeshShader):
            raise TypeError("Shader settings must match the representation")
        if not isinstance(value, expected):
            argument = "grid" if volume else "mesh"
            raise TypeError(f"Expected a nodebpy {expected.__name__} for {argument}=")
        socket = value.socket
        tree = self.node_tree
        if socket.id_data != tree or not socket.is_output:
            raise ValueError("Use an output in this tree, or read_grid for a different object")
        # A value derived from this bundle's own output would feed back into it.
        bundle = tree.nodes["Channel Bundle"]
        upstream = [socket.node]
        seen = set()
        while upstream:
            node = upstream.pop()
            if node in seen:
                continue
            if node == bundle:
                raise ValueError("Adding this socket would create a bundle cycle")
            seen.add(node)
            upstream.extend(link.from_node for inp in node.inputs for link in inp.links)
        return socket

    def _add_channel(self, name: str, socket: bpy.types.NodeSocket | None,
                     shader: VolumeShader | MeshShader | None = None,
                     defaults: shaders.BranchDefaults | None = None) -> ChannelT:
        """Create a bundle input and shader. Only the GUI passes an unlinked input."""
        if not name or not name.strip():
            raise ValueError("A channel needs a name")
        names = set(self.channels)
        name = unique_channel_name(validate_channel_name(name), names)
        tree = self._add_material().node_tree
        volume = self.is_volume
        target = geometry.add_bundle_input(self.node_tree, name, socket, grid=volume)
        if shader is None:
            shader = VolumeShader() if volume else MeshShader()
        if shader.colormap is None:
            shader = replace(shader, colormap=default_colormap(len(names)))
        shaders.add_branch(tree, target, shader, defaults)
        return self.channels[target.name]

    def _channel_bundle_input(self, ch):
        channel_bundle = self.node_group.nodes.get("Channel Bundle")
        node = self._import_node(ch)
        return associated_input(channel_bundle, node) if node is not None else None


class _Channels(Mapping[str, ChannelT]):
    """Resolve names on demand and bind each returned channel to its current Blender socket."""

    def __init__(self, obj: MultiChannelObject[ChannelT]):
        self._obj: MultiChannelObject[ChannelT] = obj

    def _sockets(self) -> Iterator[bpy.types.NodeSocket]:
        if self._obj.exists:
            bundle = self._obj.node_tree.nodes.get("Channel Bundle")
            if bundle is not None:
                yield from (s for s in bundle.inputs if s.bl_idname != "NodeSocketVirtual")

    def __getitem__(self, name: str) -> ChannelT:
        for socket in self._sockets():
            if socket.name == name:
                channel = cast(type[ChannelT], VolumeChannel if self._obj.is_volume else MeshChannel)
                return channel(self._obj, socket)
        raise KeyError(name)

    def __iter__(self) -> Iterator[str]:
        return (socket.name for socket in self._sockets())

    def __len__(self) -> int:
        return sum(1 for _ in self._sockets())
