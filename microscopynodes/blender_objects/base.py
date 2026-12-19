from contextlib import AbstractContextManager
from types import MappingProxyType
from typing import Self

import bpy
from nodebpy.builder import BundleSocket, FloatSocketGrid, GeometrySocket
from .editing import _EditSession, _edit_representation
from .styles import MeshShader
from ..data_model import SourceModel
from .channels import MeshChannel, VolumeChannel, find_import_node, set_included
from ..handle_blender_structs.node_handling import (
    expand_node_ui,
    insert_slicing,
    remove_slicing,
    set_name_socket,
)
from ..handle_blender_structs.min_keys import min_keys
from ..min_nodes.geo_nodes.combine_channels import join_microscopy_grids_and_meshes_node_group
from ..min_nodes.geo_nodes.masking.nodeMaskGrid import mask_grid_node_group
from ..min_nodes.geo_nodes.masking.nodeMaskMesh import mask_mesh_node_group
from ..min_nodes.shader_nodes import add_shaders_node, filter_geometry_by_attribute_node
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
    min_type = None # needs to be of type min_keys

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


class ChannelObject(MiNObject):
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
    def bundle(self):
        """Read the actual bundle, including outputs with no source model."""
        if not self.exists:
            return MappingProxyType({})
        combine = self.node_tree.nodes.get("Channel Bundle")
        channel = VolumeChannel if self.min_type == min_keys.VOLUME else MeshChannel
        return MappingProxyType({
            socket.name: channel(self, socket.identifier)
            for socket in combine.inputs if socket.bl_idname != "NodeSocketVirtual"
        } if combine else {})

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
            if add_shaders is not None:
                add_shaders.node_tree = add_shaders_node(self.shader_count)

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


    def set_data(self, dataset_model):
        self.dataset_name = dataset_model.name
        self.slice_cube_mode = dataset_model.slice_cube_mode
        self.set_channel_capacity(dataset_model)
        # Axes and slice cube span [0, extent] in holder space. Keep the
        # channel affines intact and move all representations together.
        origin = dataset_model.dataset_origin_world
        enabled = {ch.identifier for ch in dataset_model.channels
                   if getattr(ch.viz, self.min_type.name.lower(), False)}
        # Offsets are rebuilt when channels change. An omitted channel must
        # never display another channel's data from a recycled buffer slot.
        for node in self.import_nodes:
            identifier = node.get("_MiN_source_id", node.name.removeprefix("IMPORT_"))
            if identifier not in enabled:
                node["_MiN_unloaded"] = True
                set_included(self, node, False)
        for ch in dataset_model.channels:
            if ch.identifier in enabled:
                self.update_ch_data(ch, origin)

    def shift_imports(self, shift):
        """Keep edited affine matrices aligned when the holder origin changes."""
        for source in self.import_nodes:
            key = source.get("_MiN_source_id", source.name.removeprefix("IMPORT_"))
            node = self.node_group.nodes.get(f"channel_affine_{key}")
            if node is not None:
                for axis, delta in enumerate(shift):
                    node.inputs[12 + axis].default_value += delta

    def bind_source(self, dataset_model, channel, holder, slice_cube, shift):
        """Bind one newly prepared channel without rebuilding the other branches."""
        if any(shift):
            self.shift_imports(shift)
        if not getattr(channel.viz, self.min_type.name.lower()):
            return
        self.dataset_name = dataset_model.name
        self.slice_cube_mode = dataset_model.slice_cube_mode
        self.set_channel_capacity(dataset_model)
        self.update_ch_data(channel, dataset_model.dataset_origin_world)
        self.update_ch_settings(channel)
        self.set_holder(holder)
        self.set_parent_and_slicer(holder, slice_cube, channel)

    def update_ch_data(self, ch, origin, *, preserve_include=False):
        artifact = ch.import_for(self.min_type)
        if not artifact.constructors:
            return
        new = not self.ch_present(ch)
        if new:
            self.add_ch_to_gn(ch)
        importnode = self.import_node(ch)
        inputs = artifact.constructors[0]
        if self.min_type in (min_keys.VOLUME, min_keys.SURFACE):
            if "Vertex Offset" not in importnode.inputs:
                # v3.1.4 sockets have different identifiers. Reconnect this instance by name.
                from nodebpy.live import GroupLinks
                from ..min_nodes.geo_nodes.utilities.import_microscopy_volume import import_microscopy_volume_node_group

                links = GroupLinks(importnode.node_tree)
                importnode.node_tree = import_microscopy_volume_node_group()
                links.restore(importnode.node_tree)
                for socket in importnode.inputs:
                    socket.hide = socket.name not in ("Include", "Normalized")
            # Reset both menus when reusing an existing RAM node for a VDB.
            inputs = {"Source": "VDB", "Scale Mode": "Static Scale", **inputs}
            importnode.inputs["Scale Mode"].hide = artifact.file_backed
            apply_volume_metadata(importnode, artifact.metadata)
        self.update_import_node(importnode, inputs, ch)
        self.update_import_affine(ch, origin)
        if new or importnode.get("_MiN_unloaded"):
            if not preserve_include:
                set_included(self, importnode, True)
            importnode.pop("_MiN_unloaded", None)

    def set_settings(self, dataset_model):
        self.dataset_name = dataset_model.name
        self.slice_cube_mode = dataset_model.slice_cube_mode
        self.set_channel_capacity(dataset_model)
        for ch in dataset_model.channels:
            self.update_ch_settings(ch)
        ch = next((ch for ch in dataset_model.channels if getattr(ch.viz, self.min_type.name.lower(), False)), None)
        if ch is not None:
            self.object.rotation_euler = (0.0, 0.0, 0.0)
            self.object.scale = (1.0, 1.0, 1.0)


    def update_ch_settings(self, ch):
        node = self.import_node(ch)
        if node is None or node.get("_MiN_unloaded"):
            return
        set_included(self, node, getattr(ch.viz, self.min_type.name.lower()))
        if "_MiN_source_id" in node and "_MiN_bundle_socket" not in node:
            # A script owns publication and styling downstream of this import.
            return
        self.update_channel_bundle_name(ch)
        for socket in self.node_group.interface.items_tree:
            if (isinstance(socket, bpy.types.NodeTreeInterfaceSocket)
                    and f"[{ch.identifier}_" in socket.default_attribute_name):
                set_name_socket(socket, ch.name.replace("-", "_"))

        self.update_gn(ch)
        mat = self.add_material(ch)
        self.update_channel_shader_attribute(mat, ch)
        self.update_material(mat, ch)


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

    def update_material(self, mat, ch):
        return
    
    def update_gn(self, ch):
        return

    def init_shader(self, mat):
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        nodes.clear()

        output = nodes.new("ShaderNodeOutputMaterial")
        output.name = "Material Output"
        output.location = (1500, 0)
        output.is_active_output = True

        add_shaders = nodes.new("ShaderNodeGroup")
        add_shaders.node_tree = add_shaders_node(self.shader_count)
        add_shaders.name = "Add Shaders"
        add_shaders.width = 100
        add_shaders.location = (620, 0)
        expand_node_ui(add_shaders)
        self.frame_shader_nodes(mat, [output, add_shaders])
        return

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
        node_group = self.node_group
        nodes = node_group.nodes
        links = node_group.links

        nodes.clear()

        inputnode = nodes.new('NodeGroupInput')
        inputnode.location = (-900, 0)

        outputnode = nodes.new('NodeGroupOutput')
        outputnode.location = (1400, -100)
        outputnode.is_active_output = True

        channel_bundle = nodes.new("NodeCombineBundle")
        channel_bundle.name = "Channel Bundle"
        channel_bundle.location = (650, -100)

        join_node = nodes.new("GeometryNodeGroup")
        join_node.node_tree = join_microscopy_grids_and_meshes_node_group()
        join_node.name = "Join"
        join_node.location = (850, -100)
        if join_node.inputs.get("Holder") is not None:
            join_node.inputs["Holder"].hide_value = False

        set_material = nodes.new("GeometryNodeSetMaterial")
        set_material.name = "Set Material"
        set_material.location = (1100, -100)

        links.new(channel_bundle.outputs["Bundle"], join_node.inputs["Channel Bundle"])
        links.new(join_node.outputs["Geometry"], set_material.inputs["Geometry"])
        links.new(set_material.outputs["Geometry"], outputnode.inputs["Geometry"])
        self.frame_gn_nodes([inputnode, outputnode, channel_bundle, join_node, set_material])
        return

    def create_import(self, ch):
        """Create a source and its affine. Publication is a separate operation."""
        from ..min_nodes.geo_nodes.utilities.import_microscopy_volume import import_microscopy_volume_node_group
        from ..min_nodes.geo_nodes.utilities.import_microscopy_meshes import import_microscopy_meshes_node_group

        tree = self.node_group
        x, y = self.next_channel_location(tree.nodes["Group Input"], tree.nodes["Join"])
        node = tree.nodes.new("GeometryNodeGroup")
        node.node_tree = (import_microscopy_meshes_node_group() if self.min_type == min_keys.LABELMASK
                          else import_microscopy_volume_node_group())
        node.name = f"IMPORT_{ch.identifier}"
        node["_MiN_source_id"] = ch.identifier
        node.label = ch.name
        node.location = (x, y + 100)
        node.inputs["Include"].default_value = True
        for socket in node.inputs:
            socket.hide = socket.name not in ("Include", "Normalized")
        affine = tree.nodes.new("FunctionNodeCombineMatrix")
        affine.name = f"channel_affine_{ch.identifier}"
        affine.label = f"{ch.name} affine"
        affine.location = (x - 180, y - 90)
        for socket in affine.inputs:
            socket.hide = True
        tree.links.new(affine.outputs["Matrix"], node.inputs["Channel Affine Matrix"])
        self.frame_gn_nodes([node, affine])
        return node

    def process_import(self, ch, socket, x, y):
        return socket

    def add_ch_to_gn(self, ch):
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
        self.publish(ch, result, node)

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

    def publish(self, ch, socket, node=None):
        """Connect the bundle input and bind its branch in the shared material."""
        combine = self.node_tree.nodes["Channel Bundle"]
        kind = "FLOAT" if self.min_type == min_keys.VOLUME else "GEOMETRY"
        item = combine.bundle_items.new(kind, ch.name)
        target = combine.inputs[item.name]
        if node is not None:
            node["_MiN_bundle_socket"] = target.identifier
        self.node_tree.links.new(socket, target)
        mat = self.add_material(ch)
        self.init_channel_shader(mat, ch)
        frame = mat.node_tree.nodes[f"[frame_{ch.identifier}]"]
        frame["_MiN_bundle_socket"] = target.identifier
        return self.bundle[item.name]

    def update_channel_bundle_name(self, ch):
        combine = self.node_group.nodes["Channel Bundle"]
        socket = self.channel_bundle_input(ch)
        if socket is None:
            return
        item = next(item for item in combine.bundle_items if item.name == socket.name)
        item.name = ch.name.replace("-", "_")
        # Migrate legacy name-based bindings on the first successful rename.
        node = self.import_node(ch)
        node["_MiN_source_id"] = ch.identifier
        node["_MiN_bundle_socket"] = socket.identifier

    def update_channel_shader_attribute(self, mat, ch):
        channel_attribute = mat.node_tree.nodes.get(f"[channel_load_{ch.identifier}]")
        if channel_attribute is not None:
            channel_attribute.attribute_name = ch.name.replace("-", "_")
            channel_attribute.label = ch.name.replace("-", "_")

    def new_slice_cube_mask(self, ch, import_node):
        nodes = self.node_group.nodes
        links = self.node_group.links

        slicer = nodes.new("GeometryNodeGroup")
        slicer.name = f"SLICE_CUBE_{ch.identifier}"
        slicer.show_options = False
        if self.min_type == min_keys.LABELMASK:
            slicer.node_tree = mask_mesh_node_group()
            slicer.location = (
                import_node.location[0] + 170,
                import_node.location[1] - 100,
            )
            source_input = "Mesh"
        else:
            slicer.node_tree = mask_grid_node_group()
            slicer.location = (
                import_node.location[0] + 360,
                import_node.location[1] - 20,
            )
            slicer.width = 280
            source_input = "Grid"
        if slicer.inputs.get("With") is not None:
            slicer.inputs["With"].default_value = 'Box'
        links.new(self.slice_cube_source(import_node), slicer.inputs[source_input])
        return slicer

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
        y_offset = -self.shader_y_step * ch.slot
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

        target = add_shaders.inputs[ch.slot]
        if target.is_linked:
            target = next((s for s in add_shaders.inputs if not s.is_linked), None)
            if target is None:
                self.shader_count += 1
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


class MeshChannelObject(ChannelObject):
    shader_y_step = 500

    def add_channel(self, name: str, *, mesh: GeometrySocket, source: SourceModel | None = None,
                    shader: MeshShader | None = None) -> MeshChannel:
        return self._editing.add(name, mesh, source, shader)

    def replace_channel(self, name: str, *, mesh: GeometrySocket,
                        shader: MeshShader | None = None) -> MeshChannel:
        return self._editing.replace(name, mesh, shader)

    def init_shader(self, mat):
        super().init_shader(mat)
        nodes = mat.node_tree.nodes
        links = mat.node_tree.links
        nodes["Add Shaders"].location = (980, 0)
        nodes["Material Output"].location = (1400, 0)
        links.new(nodes["Add Shaders"].outputs[0], nodes["Material Output"].inputs["Surface"])
        return

    def init_channel_shader(self, mat, ch):
        nodes = mat.node_tree.nodes
        links = mat.node_tree.links
        y_offset = -self.shader_y_step * ch.slot

        node_attr = nodes.new(type='ShaderNodeAttribute')
        node_attr.location = (-600, y_offset)
        node_attr.name = f"[channel_load_{ch.identifier}]"
        node_attr.attribute_name = ch.name
        node_attr.label = ch.name

        filter_attribute = nodes.new("ShaderNodeGroup")
        filter_attribute.name = f"[filter_geometry_by_attribute_{ch.identifier}]"
        filter_attribute.node_tree = filter_geometry_by_attribute_node()
        filter_attribute.label = "Filter Geometry by Attribute"
        filter_attribute.location = (680, y_offset - 65)

        color_lut = nodes.new("ShaderNodeValToRGB")
        color_lut.name = f"[color_lut_{ch.identifier}]"
        color_lut.location = (-200, y_offset)
        color_lut.width = 300
        color_lut.outputs[1].hide = True

        princ = nodes.new("ShaderNodeBsdfPrincipled")
        princ.name = f"[{ch.identifier}] principled"
        princ.location = (240, y_offset)
        princ.inputs.get('Alpha').default_value = 0.8


        frame, _ = self.add_ch_to_shader(mat, ch, filter_attribute.outputs["Shader"])

        node_attr.parent = frame
        color_lut.parent = frame
        princ.parent = frame
        filter_attribute.parent = frame

        links.new(node_attr.outputs.get('Fac'), filter_attribute.inputs["Attribute"])
        links.new(color_lut.outputs[0], princ.inputs.get('Base Color'))
        links.new(color_lut.outputs[0], princ.inputs[28])
        links.new(princ.outputs[0], filter_attribute.inputs["Shader"])
        color_lut.inputs[0].default_value = 1.0
        return
