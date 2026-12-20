"""One live Blender wrapper for grid and mesh channel bundles."""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Generic, Self, TypeVar, cast, overload
from uuid import uuid4

import bpy
from nodebpy.builder import BundleSocket, FloatSocketGrid, GeometrySocket
from databpy import BlenderObject
from databpy.addon import get_uuid
from databpy.errors import LinkedObjectError

from ..blender_state.sources import ImportedSource
from ..data_model import (
    MeshShader, SourceModel, VolumeShader, default_colormap, unique_channel_name, validate_channel_name,
)
from ..handle_blender_structs.node_handling import (
    channel_frame,
    get_min_gn,
    insert_slicing,
    remove_slicing,
)
from ..handle_blender_structs.min_keys import min_keys
from ..nodes.geometry import ImportMicroscopyVolume, builders as geometry
from ..nodes.shader import builders as shaders
from . import recipes
from .base import MiNObject
from .channel_inputs import sort_panels
from .channels import MeshChannel, VolumeChannel, find_import_node, set_included
from .editing import _EditSession, _edit_representation


if TYPE_CHECKING:
    from ..blender_state.dataset import Dataset

_ChannelT = TypeVar("_ChannelT", MeshChannel, VolumeChannel)


def channel_kind(obj: bpy.types.Object) -> min_keys | None:
    """Identify the managed modifier independently of the Blender object name."""
    modifier = get_min_gn(obj)
    if modifier is None or modifier.type != "NODES" or modifier.node_group is None:
        return None
    for kind in (min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK, min_keys.CHANNELS):
        if kind.name.lower() in modifier.name.lower():
            return kind
    return None


class MultiChannelObject(MiNObject, Generic[_ChannelT]):
    """Wrap a holder child, resolving its object, sockets and material from Blender."""
    dataset: "Dataset"
    _session: _EditSession | None = None

    @property
    def _editing(self) -> _EditSession:
        if self._session is None:
            if self.min_type == min_keys.CHANNELS:
                raise RuntimeError("Use 'with obj.edit()' to edit this named graph")
            raise RuntimeError(f"Use 'with ds.{self.min_type.name.lower()}()' to edit this graph")
        return self._session

    def edit(self) -> AbstractContextManager[Self]:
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
        if self.min_type != min_keys.VOLUME or self.dataset is None:
            raise TypeError("Use ds.volume(name) or ds.mesh(name) to edit a named object")
        return self.dataset._named_object(name, volume=True)

    def read_grid(self, channel: VolumeChannel) -> FloatSocketGrid:
        return self._editing.read_grid(channel)

    def __init__(self, kind: min_keys, obj=None, *, dataset=None):
        self.min_type = kind
        self.dataset = dataset
        if dataset is None:
            super().__init__(obj)
        elif kind == min_keys.CHANNELS:
            # Named handles follow the linked databpy identity through renames.
            BlenderObject.__init__(self, obj)
        else:
            # Dataset handles can exist before their Blender child is created.
            BlenderObject.__init__(self, dataset._child_object(self.min_type))

    @property
    def exists(self) -> bool:
        if self.min_type == min_keys.CHANNELS:
            try:
                self.object
            except (LinkedObjectError, ReferenceError):
                return False
            return True
        return self.dataset is None or self.dataset._child_object(self.min_type) is not None

    @MiNObject.object.getter  # type: ignore[attr-defined]  # Retain databpy’s setter.
    def object(self) -> bpy.types.Object:
        if self.dataset is None:
            return super().object
        if self.min_type == min_keys.CHANNELS:
            child = super().object
            holder = self.dataset.holder
            if holder is None or child.parent != holder.object or channel_kind(child) is None:
                raise ReferenceError("This object is no longer a multichannel child of the dataset")
            return child
        child = self.dataset._child_object(self.min_type)
        if child is None:
            raise RuntimeError(f"This dataset has no {self.min_type.name.lower()} representation")
        if get_uuid(child) != self.uuid:
            # Adopt the current child's databpy identity, including after replacement.
            BlenderObject.__init__(self, child)
        return child

    @property
    def material(self) -> bpy.types.Material:
        return self.object.data.materials[0]

    @property
    def node_tree(self) -> bpy.types.GeometryNodeTree:
        return self.node_group

    @property
    def bundle_socket(self) -> BundleSocket:
        return BundleSocket(self.node_tree.nodes["Channel Bundle"].outputs["Bundle"])

    @property
    def bundle(self) -> Mapping[str, _ChannelT]:
        """Read the actual bundle, including outputs with no source model."""
        if not self.exists:
            return MappingProxyType({})
        combine = self.node_tree.nodes.get("Channel Bundle")
        channel = cast(type[_ChannelT], VolumeChannel if self.is_volume else MeshChannel)
        return MappingProxyType({
            socket.name: channel(self, socket.identifier)
            for socket in combine.inputs if socket.bl_idname != "NodeSocketVirtual"
        } if combine else {})

    def sort_channel_inputs(self) -> None:
        """Match modifier panels to current channel names and bundle order."""
        sort_panels(self)

    @property
    def shader_count(self) -> int:
        """Read the actual capacity, including slots added by other handles."""
        if self.exists and self.object.data.materials:
            mat = self.object.data.materials[0]
            if mat and mat.node_tree:
                combined = mat.node_tree.nodes.get("Add Shaders")
                if combined is not None:
                    return len(combined.inputs)
        return 0

    @shader_count.setter
    def shader_count(self, count: int):
        self.ensure_channel_capacity(count)

    @property
    def is_volume(self) -> bool:
        """Use the Blender object type for an existing tree, including after replacement."""
        return self.object.type == "VOLUME" if self.exists else self.min_type == min_keys.VOLUME

    def gn_frame(self):
        label = self.min_type.name.title()
        return channel_frame(self.node_tree, f"[{label} Frame]", label, recipes.frame_color(self.min_type))

    def set_holder(self, holder):
        for node in self.node_group.nodes:
            if not (node.name == "Join" or "_MiN_source_id" in node
                    or node.name.startswith(("IMPORT_ch_id", "SLICE_CUBE_ch_id"))):
                continue
            if node.inputs.get("Holder") is not None and not node.inputs["Holder"].is_linked:
                node.inputs["Holder"].default_value = holder
                node.inputs["Holder"].hide_value = False
                node.inputs["Holder"].hide = True

    def ensure_channel_capacity(self, count=None):
        if not self.exists:
            return
        if count is None:
            count = self.shader_count
        for mat in self.object.data.materials:
            if mat and mat.use_nodes and mat.node_tree:
                shaders.ensure_capacity(mat.node_tree, count)

    def init_obj(self, *, name: str | None = None, volume: bool = False):
        if self.min_type == min_keys.VOLUME or volume:
            bpy.ops.object.volume_add(align='WORLD', location=(0, 0, 0), scale=(1, 1, 1))
        else:
            bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.view_layer.objects.active
        role = self.min_type.name.lower()
        obj.name = name if name is not None else role
        if self.dataset is not None and self.dataset.holder is not None:
            obj.parent = self.dataset.holder.object
        self.object = obj
        node_group = bpy.data.node_groups.new(obj.name, 'GeometryNodeTree')
        bpy.ops.object.modifier_add(type='NODES')
        obj.modifiers[-1].node_group = node_group
        obj.modifiers[-1].name = f"[Microscopy Nodes {role}]"
        geometry.initialize(node_group, self.gn_frame())
        for dim in range(3):
            obj.lock_location[dim] = True
            obj.lock_rotation[dim] = True
            obj.lock_scale[dim] = True
        return obj

    def add_material(self, *, count=10):
        if len(self.object.data.materials) > 0 and self.object.data.materials[0] is not None:
            mat = self.object.data.materials[0]
        else:
            mat = bpy.data.materials.new(self.material_name())
            self.ensure_material_slot(mat)
            mat.use_nodes = True
            tree = mat.node_tree
            tree.nodes.clear()
            label = self.min_type.name.title()
            frame = channel_frame(tree, f"[{label} Shader Frame]", label, recipes.frame_color(self.min_type))
            shaders.initialize(tree, frame, count=count, volume=self.is_volume)
            recipes.configure_material(mat, self.min_type)
        set_material = self.node_group.nodes.get("Set Material")
        if set_material is not None and set_material.inputs.get("Material").default_value is None:
            set_material.inputs.get("Material").default_value = mat
        return mat

    def shift_imports(self, shift):
        """Keep edited affine matrices aligned when the holder origin changes."""
        for source in self.import_nodes:
            key = source.get("_MiN_source_id", source.name.removeprefix("IMPORT_"))
            node = self.node_group.nodes.get(f"channel_affine_{key}")
            if node is not None:
                for axis, delta in enumerate(shift):
                    node.inputs[12 + axis].default_value += delta

    def update_ch_data(self, ch, artifact, origin, *, preserve_include=False):
        """Bind prepared data to an existing import, including script-created nodes."""
        if not artifact.constructors:
            return
        importnode = self.import_node(ch)
        inputs = artifact.constructors[0]
        if "Grid" in importnode.outputs:
            geometry.ensure_grid_group(importnode)
            # Reset both menus when reusing an existing RAM node for a VDB.
            inputs = {"Source": "VDB", "Scale Mode": "Static Scale", **inputs}
            importnode.inputs["Scale Mode"].hide = artifact.file_backed
            geometry.apply_volume_metadata(importnode, artifact.metadata)
        self.update_import_node(importnode, inputs, ch)
        self.update_import_affine(ch, origin)
        if importnode.get("_MiN_unloaded"):
            if not preserve_include:
                set_included(self, importnode, True)
            importnode.pop("_MiN_unloaded", None)

    def update_import_node(self, import_node, inputs, ch):
        for key, val in inputs.items():
            if key == 't':
                key = 'Frame'
            if import_node.inputs.get(key) is None:
                continue
            if key == "cache_dir":
                try:
                    if bpy.path.relpath(str(val)) in {"//", "//."}:
                        val = "/"
                except ValueError:
                    pass
            if import_node.inputs.get(key).type in {"STRING", "MENU"}:
                import_node.inputs.get(key).default_value = str(val)
                continue
            try:
                import_node.inputs.get(key).default_value = int(val)
            except Exception:
                import_node.inputs.get(key).default_value = str(val)
        import_node.label = ch.name
        return

    def update_import_affine(self, ch, origin):
        affine = ch.data.holder_affine(origin)
        affine_node = self.node_group.nodes.get(f"channel_affine_{ch.identifier}")
        if affine_node is None:
            return
        for row in range(4):
            for column in range(4):
                # Combine Matrix exposes sockets by column, with four row values per column.
                affine_node.inputs[column * 4 + row].default_value = float(affine[row, column])
        return

    @property
    def import_nodes(self):
        return (node for node in self.node_group.nodes
                if "_MiN_source_id" in node or node.name.startswith("IMPORT_ch_id"))

    def import_node(self, ch):
        return find_import_node(self.node_group, ch.identifier)

    def ch_present(self, ch):
        return self.import_node(ch) is not None

    def material_name(self):
        owner = self.object.parent or self.object
        label = self.object.name if self.min_type == min_keys.CHANNELS else self.min_type.name.lower()
        return f"{owner.name} {label}"

    def create_import(self, ch, *, mesh=False):
        return geometry.create_import(self.node_tree, self.gn_frame(), name=ch.name,
                                      identifier=ch.identifier, mesh=mesh)

    def import_grid(self, source: SourceModel | ImportedSource, *, name: str | None = None) -> ImportMicroscopyVolume:
        """Bind a grid or reuse an existing Import Microscopy Volume instance."""
        return self._editing.import_grid(source, name=name)

    @overload
    def add_channel(self: MultiChannelObject[VolumeChannel], name: str, *, grid: FloatSocketGrid,
                    shader: VolumeShader | None = None, _defaults: recipes._BranchDefaults | None = None) -> VolumeChannel: ...

    @overload
    def add_channel(self: MultiChannelObject[MeshChannel], name: str, *, mesh: GeometrySocket,
                    shader: MeshShader | None = None, _defaults: recipes._BranchDefaults | None = None) -> MeshChannel: ...

    def add_channel(self, name: str, *, grid: FloatSocketGrid | None = None, mesh: GeometrySocket | None = None,
                    shader: VolumeShader | MeshShader | None = None, _defaults: recipes._BranchDefaults | None = None) -> VolumeChannel | MeshChannel:
        """Connect a grid or mesh to the bundle and add its shader to the shared material."""
        socket = self._channel_socket(grid, mesh, shader)
        return self._add_channel(name, socket, shader, _defaults)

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
                     defaults: recipes._BranchDefaults | None = None) -> _ChannelT:
        """Create a bundle input and shader. Only the GUI passes an unlinked input."""
        if defaults is None and self.dataset is not None:
            self._editing  # Require an active edit for script-created channels.
        if not name or not name.strip():
            raise ValueError("A channel needs a name")
        bundle = self.bundle
        name = unique_channel_name(validate_channel_name(name), bundle)
        tree = self.add_material().node_tree
        volume = self.is_volume
        if defaults is None:
            inputs = tree.nodes["Add Shaders"].inputs
            slot = next((i for i, inp in enumerate(inputs) if not inp.is_linked), len(inputs))
            identifier = "out_" + uuid4().hex[:12]
        else:
            identifier, slot = defaults.identifier, defaults.slot

        target = geometry.add_bundle_input(self.node_tree, name, socket, grid=volume)
        frame = shaders.branch_frame(tree, identifier=identifier, name=target.name,
                                     bundle_socket=target.identifier)
        if shader is None:
            shader = VolumeShader() if volume else MeshShader()
        if shader.colormap is None:
            shader = replace(shader, colormap=default_colormap(len(bundle)))
        if isinstance(shader, VolumeShader):
            branch = shaders.volume_branch(
                frame, name=target.name, identifier=identifier, slot=slot, style=shader,
                low=defaults.low if defaults else 0., high=defaults.high if defaults else 1.,
                histogram=defaults.histogram if defaults else None,
            )
        else:
            branch = shaders.mesh_branch(
                frame, name=target.name, identifier=identifier, slot=slot, style=shader,
                label_count=defaults.label_count if defaults else None,
            )
        shaders.connect_branch(branch, slot)
        return self.bundle[target.name]

    def update_channel_bundle_name(self, ch, name):
        combine = self.node_group.nodes["Channel Bundle"]
        socket = self.channel_bundle_input(ch)
        if socket is None:
            return
        item = next(item for item in combine.bundle_items if item.name == socket.name)
        item.name = name.replace("-", "_")
        # Migrate legacy name-based bindings on the first successful rename.
        node = self.import_node(ch)
        node["_MiN_source_id"] = ch.identifier
        node["_MiN_bundle_socket"] = socket.identifier

    def slice_cube_target(self, ch):
        anchor = self.node_group.nodes.get(f"SLICE_OUTPUT_{ch.identifier}")
        if anchor is not None:
            return anchor.inputs[0]
        mesher = self.node_group.nodes.get(f"GRID_TO_MESH_{ch.identifier}")
        if mesher is not None:
            return mesher.inputs.get("Grid")
        return self.channel_bundle_input(ch)

    def set_parent_and_slicer(self, parent, slice_cube, ch, geometry_mode):
        self.object.parent = parent
        self.object.matrix_parent_inverse.identity()
        self.configure_geometry_slicing(ch, slice_cube, geometry_mode)

        for mat in self.object.data.materials:
            if mat is None or not mat.use_nodes:
                continue
            if geometry_mode:
                remove_slicing(mat.node_tree)
            else:
                insert_slicing(mat.node_tree, slice_cube)

    def configure_geometry_slicing(self, ch, slice_cube, enabled):
        node = self.import_node(ch)
        if node is None or ("_MiN_source_id" in node and "_MiN_bundle_socket" not in node):
            return
        geometry.configure_slicing(node, ch.identifier, self.slice_cube_target(ch), slice_cube, enabled)

    def channel_bundle_input(self, ch):
        channel_bundle = self.node_group.nodes.get("Channel Bundle")
        if channel_bundle is None:
            return None
        node = self.import_node(ch)
        if node is not None and "_MiN_bundle_socket" in node:
            key = node["_MiN_bundle_socket"]
            return next((s for s in channel_bundle.inputs if s.identifier == key), None)
        return channel_bundle.inputs.get(channel_bundle.get(f"channel_{ch.identifier}", ch.name))
