from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Generic, Self, TypeVar
from uuid import uuid4

import bpy
from nodebpy.builder import BundleSocket, FloatSocketGrid, GeometrySocket
from .editing import _EditSession, _edit_representation
from .channel_inputs import sort_panels
from ..data_model import MeshShader, VolumeShader, default_colormap, unique_channel_name, validate_channel_name
from .channels import MeshChannel, VolumeChannel, find_import_node, set_included
from ..handle_blender_structs.node_handling import (
    channel_frame,
    insert_slicing,
    remove_slicing,
    set_name_socket,
)
from ..handle_blender_structs.min_keys import min_keys
from ..nodes.geometry import builders as geometry
from ..nodes.shader import builders as shaders
from ..ui.preferences import addon_preferences
from databpy import BlenderObject
from databpy.addon import get_uuid


class MiNObject(BlenderObject):
    exists = True
    min_type: min_keys

    def __init__(self, obj=None):
        super().__init__(obj) 
        if obj is None:
            obj = self.init_obj()
    
    def init_obj(self):
        bpy.ops.mesh.primitive_cube_add()
        self.object = bpy.context.view_layer.objects.active
        self.object.name = self.min_type.name.lower()

    def ensure_material_slot(self, mat, slot_index=0):
        materials = self.object.data.materials
        if any(slot == mat for slot in materials if slot is not None):
            return mat
        if len(materials) > slot_index and materials[slot_index] is None:
            materials[slot_index] = mat
            return mat
        materials.append(mat)
        return mat

    def set_data(self, dataset_model):
        return
    
    @property
    def min_gn(self):
        for mod in self.object.modifiers:
            if 'Microscopy Nodes' in mod.name:
                return mod

    @property 
    def node_group(self):
        if self.min_gn is not None:
            return self.min_gn.node_group

    @property
    def gn_mod(self):
        return self.min_gn


if TYPE_CHECKING:
    from ..blender_state.dataset import Dataset

_ChannelT = TypeVar("_ChannelT", MeshChannel, VolumeChannel)


@dataclass(frozen=True)
class _BranchDefaults:
    """Initial shader layout and data range for a prepared import only."""
    identifier: str
    slot: int
    metadata: dict


class ChannelObject(MiNObject, Generic[_ChannelT]):
    _channel_type: type[_ChannelT]
    dataset: "Dataset"
    _session: _EditSession | None = None

    @property
    def _editing(self) -> _EditSession:
        if self._session is None:
            raise RuntimeError(f"Use 'with ds.{self.min_type.name.lower()}()' to edit this graph")
        return self._session

    def edit(self) -> AbstractContextManager[Self]:
        return _edit_representation(self)

    __call__ = edit

    def read_grid(self, channel: VolumeChannel) -> FloatSocketGrid:
        return self._editing.read_grid(channel)

    def __init__(self, obj=None, *, dataset=None):
        self.dataset = dataset
        if dataset is None:
            super().__init__(obj)
        else:
            # Dataset handles can exist before their Blender child is created.
            BlenderObject.__init__(self, dataset._child_object(self.min_type))

    @property
    def exists(self) -> bool:
        return self.dataset is None or self.dataset._child_object(self.min_type) is not None

    @MiNObject.object.getter
    def object(self) -> bpy.types.Object:
        if self.dataset is None:
            return super().object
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
        return MappingProxyType({
            socket.name: self._channel_type(self, socket.identifier)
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

    blend_method = None
    gn_frame_label = None
    frame_color = (0.663, 0.506, 0.506)

    def gn_frame(self):
        return channel_frame(self.node_tree, f"[{self.gn_frame_label} Frame]",
                             self.gn_frame_label, self.frame_color)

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

    @staticmethod
    def _required_slots(model):
        buffer = int(getattr(addon_preferences(bpy.context), "extra_channel_slots", 2))
        return max(ch.slot for ch in model.channels) + 1 + buffer

    def init_obj(self):
        if self.min_type == min_keys.VOLUME: # makes the icon show up
            bpy.ops.object.volume_add(align='WORLD', location=(0, 0, 0), scale=(1, 1, 1))
        else:
            bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.view_layer.objects.active
        name = self.min_type.name.lower()
        obj.name = name
        self.object = obj
        node_group = bpy.data.node_groups.new(name, 'GeometryNodeTree')
        bpy.ops.object.modifier_add(type='NODES')
        obj.modifiers[-1].node_group = node_group
        obj.modifiers[-1].name = f"[Microscopy Nodes {name}]"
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
            frame = channel_frame(tree, f"[{self.gn_frame_label} Shader Frame]",
                                  self.gn_frame_label, self.frame_color)
            shaders.initialize(tree, frame, count=count, volume=self.min_type == min_keys.VOLUME)
            if self.blend_method:
                mat.blend_method = self.blend_method
        set_material = self.node_group.nodes.get("Set Material")
        if set_material is not None and set_material.inputs.get("Material").default_value is None:
            set_material.inputs.get("Material").default_value = mat
        return mat

    def _add_channels(self, model, channels, slice_cube_mode, holder, slice_cube, *, append, update_settings, initialize):
        """Bind one prepared batch. Only a reload can unload omitted sources."""
        geometry_mode = slice_cube_mode == "GEOMETRY"
        count = self._required_slots(model)
        self.ensure_channel_capacity(count)
        if not append:
            enabled = {ch.identifier for ch, _ in channels}
            # Omitted imports must never sample a recycled RAM offset.
            for node in self.import_nodes:
                if node.get("_MiN_source_id", node.name.removeprefix("IMPORT_")) not in enabled:
                    node["_MiN_unloaded"] = True
                    set_included(self, node, False)

        origin = -holder.dataset_intermediate_bbox[0]
        if initialize:
            self.object.parent = holder.object
            self.object.matrix_parent_inverse.identity()
            self.set_holder(holder.object)
        for ch, viz in channels:
            artifact = ch.products["label_mesh" if self.min_type == min_keys.LABELMASK else "grid"]
            if artifact.constructors and not self.ch_present(ch):
                self.add_material(count=count)
                self._add_default_channel(ch, viz, artifact.metadata, geometry_mode)
            self.update_ch_data(ch, artifact, origin)
            node = self.import_node(ch)
            if node is None:
                continue
            node.inputs["Holder"].default_value = holder.object
            if update_settings or initialize or append:
                self.update_ch_settings(ch, viz)
                if initialize or update_settings:
                    self.set_parent_and_slicer(holder.object, slice_cube, ch, geometry_mode)
                else:
                    # Appending must preserve existing transforms and shader links.
                    self.configure_geometry_slicing(ch, slice_cube, geometry_mode)
            elif slice_cube is not None:
                slicer = self.node_group.nodes.get("SLICE_CUBE_" + ch.identifier)
                if slicer and slicer.inputs["Object"].default_value is None:
                    slicer.inputs["Object"].default_value = slice_cube
        self.sort_channel_inputs()
        if not append:
            self.set_holder(holder.object)
        if channels and update_settings:
            self.object.rotation_euler = (0.0, 0.0, 0.0)
            self.object.scale = (1.0, 1.0, 1.0)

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
        if self.min_type in (min_keys.VOLUME, min_keys.SURFACE):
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

    def set_settings(self, dataset_model, channels):
        self.ensure_channel_capacity(self._required_slots(dataset_model))
        for ch, viz in channels:
            self.update_ch_settings(ch, viz)
        self.sort_channel_inputs()
        if any(getattr(viz, self.min_type.name.lower()) for _, viz in channels):
            self.object.rotation_euler = (0.0, 0.0, 0.0)
            self.object.scale = (1.0, 1.0, 1.0)


    def update_ch_settings(self, ch, viz):
        node = self.import_node(ch)
        if node is None or node.get("_MiN_unloaded"):
            return
        node.label = ch.name
        set_included(self, node, getattr(viz, self.min_type.name.lower()))
        if "_MiN_source_id" in node and "_MiN_bundle_socket" not in node:
            # A script owns the channels and styling downstream of this import.
            return
        socket = self.channel_bundle_input(ch)
        if socket is None:
            return
        entry = self.bundle[socket.name]
        if entry._branch:
            entry.shader.frame["_MiN_bundle_socket"] = socket.identifier
        self.update_channel_bundle_name(ch, viz.name)
        for socket in self.node_group.interface.items_tree:
            if (isinstance(socket, bpy.types.NodeTreeInterfaceSocket)
                    and f"[{ch.identifier}_" in socket.default_attribute_name):
                set_name_socket(socket, viz.name.replace("-", "_"))

        self.update_gn(ch)
        if entry._branch:
            branch = entry.shader
            branch.frame.label = entry.name
            self.update_material(branch, ch, viz)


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

    def update_material(self, branch, ch, viz):
        branch.apply_defaults(self._default_shader(viz))

    def _default_shader(self, viz):
        return viz.volume_shader if self.min_type == min_keys.VOLUME else viz.mesh_shader

    def update_gn(self, ch):
        return

    def material_name(self):
        owner = self.object.parent or self.object
        return f"{owner.name} {self.min_type.name.lower()}"

    def build_shader(self, frame, name, identifier, slot, metadata):
        raise NotImplementedError

    def create_import(self, ch):
        return geometry.create_import(self.node_tree, self.gn_frame(), name=ch.name,
                                      identifier=ch.identifier, mesh=self.min_type == min_keys.LABELMASK)

    def _add_default_channel(self, ch, viz, metadata, geometry_mode):
        node = self.create_import(ch)
        socket = geometry.slice_anchor(node, ch.identifier, enabled=geometry_mode)
        defaults = _BranchDefaults(ch.identifier, ch.slot, metadata)
        entry = self._from_import(viz, socket, defaults)
        node["_MiN_bundle_socket"] = entry._input.identifier

    def _from_import(self, viz, socket, defaults):
        raise NotImplementedError

    def _channel_socket(self, value, shader, *, allow_empty=False):
        volume = self.min_type == min_keys.VOLUME
        expected = FloatSocketGrid if volume else GeometrySocket
        if shader is not None and not isinstance(shader, VolumeShader if volume else MeshShader):
            raise TypeError("Shader settings must match the representation")
        if value is None and allow_empty:
            return None
        if not isinstance(value, expected):
            raise TypeError(f"Expected a nodebpy {expected.__name__}")
        socket = value.socket
        if socket.id_data != self.node_tree or not socket.is_output:
            raise ValueError("Use an output in this tree, or read_grid for a different object")
        # A value derived from this bundle's own output would feed back into it.
        upstream = [socket.node]
        seen = set()
        while upstream:
            node = upstream.pop()
            if node in seen:
                continue
            if node == self.node_tree.nodes["Channel Bundle"]:
                raise ValueError("Adding this socket would create a bundle cycle")
            seen.add(node)
            upstream.extend(link.from_node for inp in node.inputs for link in inp.links)
        return socket

    def _add_channel(self, name: str, value: FloatSocketGrid | GeometrySocket | None,
                     shader: VolumeShader | MeshShader | None, defaults: _BranchDefaults | None) -> _ChannelT:
        """Create a named bundle input and its corresponding material branch."""
        if defaults is None and self.dataset is not None and self._session is None:
            raise RuntimeError(f"Use 'with ds.{self.min_type.name.lower()}()' to edit this graph")
        socket = self._channel_socket(value, shader, allow_empty=True)
        if not name or not name.strip():
            raise ValueError("A channel needs a name")
        bundle = self.bundle
        name = unique_channel_name(validate_channel_name(name), bundle)
        tree = self.add_material().node_tree
        volume = self.min_type == min_keys.VOLUME
        if defaults is None:
            inputs = tree.nodes["Add Shaders"].inputs
            slot = next((i for i, inp in enumerate(inputs) if not inp.is_linked), len(inputs))
            identifier = "out_" + uuid4().hex[:12]
            metadata = {}
        else:
            identifier, slot, metadata = defaults.identifier, defaults.slot, defaults.metadata

        target = geometry.add_bundle_input(self.node_tree, name, socket, grid=volume)
        frame = shaders.branch_frame(tree, identifier=identifier, name=target.name,
                                     bundle_socket=target.identifier)
        branch = self.build_shader(frame, target.name, identifier, slot, metadata)
        shaders.connect_branch(branch, slot)
        entry = self.bundle[target.name]
        if shader is None:
            shader = VolumeShader() if volume else MeshShader()
        # Fill missing controls without mutating a style reused by other channels.
        entry.shader.apply(replace(
            shader,
            colormap=default_colormap(len(bundle)) if shader.colormap is None else shader.colormap,
            emission=True if shader.emission is None else shader.emission,
        ))
        return entry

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
        if self.min_type == min_keys.SURFACE:
            mesher = self.node_group.nodes.get(f"GRID_TO_MESH_{ch.identifier}")
            return mesher.inputs["Grid"] if mesher else None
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


class MeshChannelObject(ChannelObject[MeshChannel]):
    _channel_type = MeshChannel

    def add_channel(self, name: str, *, mesh: GeometrySocket | None = None,
                    shader: MeshShader | None = None, _defaults: _BranchDefaults | None = None) -> MeshChannel:
        """Add a mesh and shader to this bundle. Omit mesh for an empty channel."""
        return self._add_channel(name, mesh, shader, _defaults)

    def replace_channel(self, name: str, *, mesh: GeometrySocket,
                        shader: MeshShader | None = None) -> MeshChannel:
        return self._editing.replace(name, mesh, shader)

    def build_shader(self, frame, name, identifier, slot, metadata):
        return shaders.mesh_branch(frame, name=name, identifier=identifier, slot=slot)
