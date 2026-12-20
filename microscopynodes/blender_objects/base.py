from collections.abc import Mapping
from contextlib import AbstractContextManager
from types import MappingProxyType
from typing import TYPE_CHECKING, Generic, Self, TypeVar
from uuid import uuid4

import bpy
from nodebpy import TreeBuilder, geometry as g, shader as s
from nodebpy.builder import BundleSocket, FloatSocketGrid, GeometrySocket
from .editing import _EditSession, _edit_representation
from .styles import Output
from .channel_inputs import sort_panels
from ..data_model import MeshShader, VolumeShader, default_colormap
from .channels import MeshChannel, VolumeChannel, find_import_node, set_included
from ..handle_blender_structs.node_handling import (
    expand_node_ui,
    insert_slicing,
    remove_slicing,
    set_name_socket,
)
from ..handle_blender_structs.min_keys import min_keys
from ..nodes import geometry as mg
from ..nodes import shader as ms
from ..ui.preferences import addon_preferences
from databpy import BlenderObject
from databpy.addon import get_uuid


def apply_volume_metadata(node, metadata):
    node.inputs["VDB Minimum"].default_value = metadata["vdb_min"]
    node.inputs["VDB Maximum"].default_value = metadata["vdb_max"]
    node.inputs["Original Maximum"].default_value = metadata["data_max"]
    node.inputs["Grid Name"].default_value = "data"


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

    shader_count = 10
    gn_frame_label = None
    frame_color = (0.663, 0.506, 0.506)

    @property
    def gn_frame_name(self):
        label = self.gn_frame_label or self.min_type.name.title()
        return f"[{label} Frame]"

    def gn_frame(self):
        nodes = self.node_group.nodes
        frame = nodes.get(self.gn_frame_name)
        if frame is None:
            frame = nodes.new("NodeFrame")
            frame.name = self.gn_frame_name
        frame.label = self.gn_frame_label or self.min_type.name.title()
        frame.label_size = 50
        frame.shrink = True
        frame.use_custom_color = True
        frame.color = self.frame_color
        return frame

    def frame_gn_nodes(self, node_list=None):
        frame = self.gn_frame()
        nodes = node_list or list(self.node_group.nodes)
        for node in nodes:
            if node is None or node is frame:
                continue
            node.parent = frame
        return frame

    @property
    def shader_frame_name(self):
        label = self.gn_frame_label or self.min_type.name.title()
        return f"[{label} Shader Frame]"

    def shader_frame(self, mat):
        nodes = mat.node_tree.nodes
        frame = nodes.get(self.shader_frame_name)
        if frame is None:
            frame = nodes.new("NodeFrame")
            frame.name = self.shader_frame_name
        frame.label = self.gn_frame_label or self.min_type.name.title()
        frame.label_size = 50
        frame.shrink = True
        frame.use_custom_color = True
        frame.color = self.frame_color
        return frame

    def frame_shader_nodes(self, mat, node_list=None):
        frame = self.shader_frame(mat)
        nodes = node_list or list(mat.node_tree.nodes)
        for node in nodes:
            if node is None or node is frame:
                continue
            node.parent = frame
        return frame

    def set_holder(self, holder):
        for node in self.node_group.nodes:
            if not (node.name == "Join" or "_MiN_source_id" in node
                    or node.name.startswith(("IMPORT_ch_id", "SLICE_CUBE_ch_id"))):
                continue
            if node.inputs.get("Holder") is not None and not node.inputs["Holder"].is_linked:
                node.inputs["Holder"].default_value = holder
                node.inputs["Holder"].hide_value = False
                node.inputs["Holder"].hide = True

    def set_channel_capacity(self, dataset_model):
        pref_buffer = int(getattr(addon_preferences(bpy.context), "extra_channel_slots", 2))
        self.shader_count = max(ch.slot for ch in dataset_model.channels) + 1 + pref_buffer
        # Never shrink away custom or reassigned shader inputs.
        for mat in self.object.data.materials:
            add = mat.node_tree.nodes.get("Add Shaders") if mat and mat.node_tree else None
            if add:
                self.shader_count = max(self.shader_count, len(add.inputs))
        self.ensure_channel_capacity()

    def ensure_channel_capacity(self):
        if self.object is None or not hasattr(self.object.data, "materials"):
            return
        for mat in self.object.data.materials:
            if mat is None or not mat.use_nodes or mat.node_tree is None:
                continue
            add_shaders = mat.node_tree.nodes.get("Add Shaders")
            if add_shaders is not None and len(add_shaders.inputs) < self.shader_count:
                add_shaders.node_tree = ms.AddShaders.create_group(self.shader_count)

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
        node_group.interface.new_socket(name='Geometry', in_out="OUTPUT",socket_type='NodeSocketGeometry')
        self.init_gn()
        for dim in range(3):
            obj.lock_location[dim] = True
            obj.lock_rotation[dim] = True
            obj.lock_scale[dim] = True
        return obj

    def add_material(self, ch):
        material_name = self.material_name()
        if len(self.object.data.materials) > 0 and self.object.data.materials[0] is not None:
            mat = self.object.data.materials[0]
        else:
            mat = bpy.data.materials.new(material_name)
            self.ensure_material_slot(mat)
            self.init_shader(mat)
        set_material = self.node_group.nodes.get("Set Material")
        if set_material is not None and set_material.inputs.get("Material").default_value is None:
            set_material.inputs.get("Material").default_value = mat
        return mat


    def _add_channels(self, model, channels, slice_cube_mode, holder, slice_cube, *, append, update_settings, initialize):
        """Bind one prepared batch. Only a reload can unload omitted sources."""
        self.dataset_name = model.name
        self.slice_cube_mode = slice_cube_mode
        self.set_channel_capacity(model)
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
                self.add_ch_to_gn(ch, viz, artifact.metadata)
            self.update_ch_data(ch, artifact, origin)
            node = self.import_node(ch)
            if node is None:
                continue
            node.inputs["Holder"].default_value = holder.object
            if update_settings or initialize or append:
                self.update_ch_settings(ch, viz)
                if initialize or update_settings:
                    self.set_parent_and_slicer(holder.object, slice_cube, ch)
                else:
                    # Appending must preserve existing transforms and shader links.
                    self.configure_geometry_slicing(ch, slice_cube, self.slice_cube_mode == "GEOMETRY")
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
            if "Vertex Offset" not in importnode.inputs:
                # v3.1.4 sockets have different identifiers. Reconnect this instance by name.
                from nodebpy.live import GroupLinks

                links = GroupLinks(importnode.node_tree)
                importnode.node_tree = mg.ImportMicroscopyVolume.create_group()
                links.restore(importnode.node_tree)
                for socket in importnode.inputs:
                    socket.hide = socket.name not in ("Include", "Normalized")
            # Reset both menus when reusing an existing RAM node for a VDB.
            inputs = {"Source": "VDB", "Scale Mode": "Static Scale", **inputs}
            importnode.inputs["Scale Mode"].hide = artifact.file_backed
            apply_volume_metadata(importnode, artifact.metadata)
        self.update_import_node(importnode, inputs, ch)
        self.update_import_affine(ch, origin)
        if importnode.get("_MiN_unloaded"):
            if not preserve_include:
                set_included(self, importnode, True)
            importnode.pop("_MiN_unloaded", None)

    def set_settings(self, dataset_model, channels, slice_cube_mode):
        self.dataset_name = dataset_model.name
        self.slice_cube_mode = slice_cube_mode
        self.set_channel_capacity(dataset_model)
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
            # A script owns publication and styling downstream of this import.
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

    def init_shader(self, mat):
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        nodes.clear()

        with TreeBuilder.shader(mat.node_tree, arrange=None, split_inputs=False):
            combined = ms.AddShaders(self.shader_count).props(width=100)
            combined.node.name = "Add Shaders"
            combined.node.location = (620, 0)
            expand_node_ui(combined.node)
            if self.min_type == min_keys.VOLUME:
                output = s.MaterialOutput(volume=combined.o.shader, is_active_output=True)
            else:
                output = s.MaterialOutput(surface=combined.o.shader, is_active_output=True)
            output.node.name = "Material Output"
            output.node.location = (1500, 0)
        self.frame_shader_nodes(mat, [output.node, combined.node])

    def material_name(self):
        dataset_name = getattr(self, "dataset_name", None)
        if not dataset_name and self.object.parent is not None:
            dataset_name = self.object.parent.name
        if not dataset_name:
            dataset_name = self.object.name
        return f"{dataset_name} {self.min_type.name.lower()}"

    def init_channel_shader(self, mat, ch):
        raise NotImplementedError(f"{type(self).__name__} must implement init_channel_shader()")

    def init_gn(self):
        self.node_group.nodes.clear()
        with TreeBuilder.geometry(self.node_group, arrange=None, split_inputs=False) as tree:
            inputs = g.GroupInput()
            inputs.node.location = (-900, 0)
            bundle = g.CombineBundle()
            bundle.node.name = "Channel Bundle"
            bundle.node.location = (650, -100)
            join = mg.JoinMicroscopyGridsAndMeshes(channel_bundle=bundle.o.bundle)
            join.node.name = "Join"
            join.node.location = (850, -100)
            material = g.SetMaterial(geometry=join.o.geometry)
            material.node.name = "Set Material"
            material.node.location = (1100, -100)
            output = g.GroupOutput()
            output.node.location = (1400, -100)
            tree.link(material.o.geometry, output.node.inputs["Geometry"])
        self.frame_gn_nodes([inputs.node, output.node, bundle.node, join.node, material.node])

    def create_import(self, ch):
        """Create a source and its affine. Publication is a separate operation."""

        tree = self.node_group
        x, y = self.next_channel_location(tree.nodes["Group Input"], tree.nodes["Join"])
        group = mg.ImportMicroscopyMeshes if self.min_type == min_keys.LABELMASK else mg.ImportMicroscopyVolume
        with TreeBuilder.geometry(tree, arrange=None, split_inputs=False):
            matrix = g.CombineMatrix()
            node = group(include=True, channel_affine_matrix=matrix.o.matrix).node
        affine = matrix.node
        node.name = f"IMPORT_{ch.identifier}"
        node["_MiN_unloaded"] = True
        node["_MiN_source_id"] = ch.identifier
        node.label = ch.name
        node.location = (x, y + 100)
        for socket in node.inputs:
            socket.hide = socket.name not in ("Include", "Normalized")
        affine.name = f"channel_affine_{ch.identifier}"
        affine.label = f"{ch.name} affine"
        affine.location = (x - 180, y - 90)
        for socket in affine.inputs:
            socket.hide = True
        self.frame_gn_nodes([node, affine])
        return node

    def process_import(self, ch, socket, x, y):
        return socket

    def add_ch_to_gn(self, ch, viz, metadata):
        node = self.create_import(ch)
        source, slicer = self.slice_cube_channel_output(ch, node)
        if slicer is not None:
            self.frame_gn_nodes([slicer])
        # Slicing owns only this short connection. A later custom branch can
        # consume the reroute and survive a change of slice mode.
        anchor = self.node_tree.nodes.new("NodeReroute")
        anchor.name = f"SLICE_OUTPUT_{ch.identifier}"
        anchor.parent = node.parent
        anchor.location = (node.location.x + 660, node.location.y)
        self.node_tree.links.new(source, anchor.inputs[0])
        result = self.process_import(ch, anchor.outputs[0], node.location.x, node.location.y - 100)
        output = Output(viz.name, ch.identifier, ch.slot, self._default_shader(viz), metadata)
        return self.publish(output, result, node)

    def next_channel_location(self, in_node, join_node):
        min_y_loc = in_node.location[1] + 300
        skip_names = {
            in_node.name,
            "Group Output",
            "Channel Bundle",
            join_node.name,
            "Set Material",
            self.gn_frame_name,
        }
        for node in self.node_group.nodes:
            if node.name not in skip_names:
                min_y_loc = min(min_y_loc, node.location[1])
        return in_node.location[0] + 400, min_y_loc - 300

    def publish_output(self, name, socket=None):
        """Create a derived output, optionally leaving its bundle input open for the GUI."""
        mat = self.add_material(None)
        inputs = mat.node_tree.nodes["Add Shaders"].inputs
        slot = next((i for i, inp in enumerate(inputs) if not inp.is_linked), len(inputs))
        shader_type = VolumeShader if self.min_type == min_keys.VOLUME else MeshShader
        shader = shader_type(colormap=default_colormap(len(self.bundle)), emission=True)
        metadata = {"threshold": 0.0, "max": 1}
        output = Output(name, "out_" + uuid4().hex[:12], slot, shader, metadata)
        return self.publish(output, socket)

    def publish(self, ch, socket, node=None):
        """Connect the bundle input and bind its branch in the shared material."""
        combine = self.node_tree.nodes["Channel Bundle"]
        kind = "FLOAT" if self.min_type == min_keys.VOLUME else "GEOMETRY"
        item = combine.bundle_items.new(kind, ch.name)
        target = combine.inputs[item.name]
        if node is not None:
            node["_MiN_bundle_socket"] = target.identifier
        if socket is not None:
            self.node_tree.links.new(socket, target)
        mat = self.add_material(ch)
        self.init_channel_shader(mat, ch)
        frame = mat.node_tree.nodes[f"[frame_{ch.identifier}]"]
        frame["_MiN_bundle_socket"] = target.identifier
        entry = self.bundle[item.name]
        entry.shader.apply_defaults(ch.shader)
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

    def new_slice_cube_mask(self, ch, import_node):
        source = self.slice_cube_source(import_node)
        x, y = import_node.location
        with TreeBuilder.geometry(self.node_group, arrange=None, split_inputs=False):
            if self.min_type == min_keys.LABELMASK:
                slicer = mg.MaskMesh(mesh=GeometrySocket(source), with_="Box")
                slicer.node.location = (x + 170, y - 100)
            else:
                slicer = mg.MaskGrid(grid=FloatSocketGrid(source), with_="Box").props(width=280)
                slicer.node.location = (x + 360, y - 20)
        slicer.node.name = f"SLICE_CUBE_{ch.identifier}"
        return slicer.node

    def slice_cube_source(self, import_node):
        output_name = "Geometry" if self.min_type == min_keys.LABELMASK else "Grid"
        return import_node.outputs[output_name]

    def slice_cube_target(self, ch):
        anchor = self.node_group.nodes.get(f"SLICE_OUTPUT_{ch.identifier}")
        if anchor is not None:
            return anchor.inputs[0]
        if self.min_type == min_keys.SURFACE:
            mesher = self.node_group.nodes.get(f"GRID_TO_MESH_{ch.identifier}")
            return mesher.inputs["Grid"] if mesher else None
        return self.channel_bundle_input(ch)

    def slice_cube_channel_output(self, ch, import_node):
        source = self.slice_cube_source(import_node)
        if getattr(self, "slice_cube_mode", "SHADER") != "GEOMETRY":
            return source, None
        slicer = self.new_slice_cube_mask(ch, import_node)
        return slicer.outputs["Inside Mask"], slicer

    def add_ch_to_shader(self, mat, ch, shader_socket):
        nodes = mat.node_tree.nodes
        links = mat.node_tree.links
        add_shaders = nodes["Add Shaders"]

        frame = nodes.new("NodeFrame")
        frame.name = f"[frame_{ch.identifier}]"
        frame["_MiN_source_id"] = ch.identifier
        frame.label = ch.name
        frame.use_custom_color = True
        frame.color = (0.0, 0.0, 0.0)
        frame.label_size = 50
        frame.shrink = True
        master_frame = nodes.get(self.shader_frame_name)
        if master_frame is not None:
            frame.parent = master_frame

        target = add_shaders.inputs[ch.slot] if ch.slot < len(add_shaders.inputs) else None
        if target is None or target.is_linked:
            target = next((s for s in add_shaders.inputs if not s.is_linked), None)
            if target is None:
                self.shader_count = len(add_shaders.inputs) + 1
                self.ensure_channel_capacity()
                target = add_shaders.inputs[-1]
        links.new(shader_socket, target)
        return frame, add_shaders

    def set_parent_and_slicer(self, parent, slice_cube, ch):
        self.object.parent = parent
        self.object.matrix_parent_inverse.identity()
        geometry_mode = getattr(self, "slice_cube_mode", "SHADER") == "GEOMETRY"
        self.configure_geometry_slicing(ch, slice_cube, geometry_mode)

        for mat in self.object.data.materials:
            if mat is None or not mat.use_nodes:
                continue
            if geometry_mode:
                remove_slicing(mat.node_tree)
            else:
                insert_slicing(mat.node_tree, slice_cube)

    def configure_geometry_slicing(self, ch, slice_cube, enabled):
        nodes = self.node_group.nodes
        import_node = self.import_node(ch)
        if import_node is None or ("_MiN_source_id" in import_node and "_MiN_bundle_socket" not in import_node):
            return
        target = self.slice_cube_target(ch)
        slicer = nodes.get(f"SLICE_CUBE_{ch.identifier}")

        if target is None or not target.is_linked or target.links[0].from_node not in (import_node, slicer):
            # An edited path owns this connection, including on settings reload.
            return
        if not enabled:
            self.replace_input_link(target, self.slice_cube_source(import_node))
            if slicer is not None and not any(socket.is_linked for socket in slicer.outputs):
                nodes.remove(slicer)
            return

        if slicer is None:
            slicer = self.new_slice_cube_mask(ch, import_node)
            slicer.parent = self.gn_frame()
        slicer.inputs["Object"].default_value = slice_cube
        self.replace_input_link(target, slicer.outputs["Inside Mask"])

    def channel_bundle_input(self, ch):
        channel_bundle = self.node_group.nodes.get("Channel Bundle")
        if channel_bundle is None:
            return None
        node = self.import_node(ch)
        if node is not None and "_MiN_bundle_socket" in node:
            key = node["_MiN_bundle_socket"]
            return next((s for s in channel_bundle.inputs if s.identifier == key), None)
        return channel_bundle.inputs.get(channel_bundle.get(f"channel_{ch.identifier}", ch.name))

    def replace_input_link(self, input_socket, output_socket):
        for link in list(input_socket.links):
            self.node_group.links.remove(link)
        self.node_group.links.new(output_socket, input_socket)


class MeshChannelObject(ChannelObject[MeshChannel]):
    _channel_type = MeshChannel
    shader_y_step = 500

    def add_channel(self, name: str, *, mesh: GeometrySocket,
                    shader: MeshShader | None = None) -> MeshChannel:
        return self._editing.add(name, mesh, shader)

    def replace_channel(self, name: str, *, mesh: GeometrySocket,
                        shader: MeshShader | None = None) -> MeshChannel:
        return self._editing.replace(name, mesh, shader)

    def init_shader(self, mat):
        super().init_shader(mat)
        nodes = mat.node_tree.nodes
        nodes["Add Shaders"].location = (980, 0)
        nodes["Material Output"].location = (1400, 0)

    def init_channel_shader(self, mat, ch):
        y = -self.shader_y_step * ch.slot
        with TreeBuilder.shader(mat.node_tree, arrange=None, split_inputs=False):
            attribute = s.Attribute(attribute_name=ch.name).props(label=ch.name)
            attribute.node.name = f"[channel_load_{ch.identifier}]"
            attribute.node.location = (-600, y)
            lut = s.ColorRamp(factor=1.0).props(width=300, hide_outputs=["Alpha"])
            lut.node.name = f"[color_lut_{ch.identifier}]"
            lut.node.location = (-200, y)
            principled = s.PrincipledBSDF(
                base_color=lut.o.color, emission_color=lut.o.color, alpha=0.8,
            )
            principled.node.name = f"[{ch.identifier}] principled"
            principled.node.location = (240, y)
            filtered = ms.FilterGeometryByAttribute(
                shader=principled, attribute=attribute.o.factor,
            ).props(label="Filter Geometry by Attribute")
            filtered.node.name = f"[filter_geometry_by_attribute_{ch.identifier}]"
            filtered.node.location = (680, y - 65)

        frame, _ = self.add_ch_to_shader(mat, ch, filtered.o.shader.socket)
        for branch in (attribute, lut, principled, filtered):
            branch.node.parent = frame
