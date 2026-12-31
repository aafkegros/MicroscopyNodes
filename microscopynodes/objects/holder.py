import bpy
import databpy as db
import numpy as np
from databpy import create_object, vec3
from nodebpy import TreeBuilder, geometry as g
from nodebpy.builder import CustomGeometryGroup
from nodebpy.types import InputFloat, InputGeometry, InputInteger, InputVector

from .base import MiNObject
from ..nodes.geometry.utilities.holder_bundle_inputs import HOLDER_BUNDLE_ITEMS
from ..blender.keyframes import REQUESTED_FRAME, ensure_dataset_frame_animation
from ..blender.modifiers import set_modifier_input
from ..blender.constants import min_keys

HOLDER_NODE_GROUP_NAME = "Microscopy Nodes Holder"
HOLDER_INTERNAL_NODE_GROUP_NAME = "Microscopy Nodes Holder Internal"
HOLDER_NODE_GROUP_BUILDER = "single-internal-node"


class Holder(MiNObject):
    min_type = min_keys.HOLDER
    DATASET_INTERMEDIATE_BBOX = "_MiN_dataset_intermediate_bbox"
    DATASET_INPUT_SCALE = "_MiN_dataset_input_scale"
    PACKED = "_MiN_packed_volume_data"
    SCENE_IMPORT_OFFSET = "_MiN_scene_import_offset"
    SCENE_IMPORT_TRANSFORM_ATTRIBUTE = "scene import transform"

    def _init_obj(self):
        self.object = create_object(
            vertices=np.zeros((1, 3), dtype=float),
            name=self.min_type.name.lower(),
            collection=bpy.context.collection,
        )
        self.object.name = self.min_type.name.lower()
        return self.object

    def set_storage_defaults(self, option, path):
        """Defaults for future imports. Existing bindings own their applied settings."""
        self.object["_MiN_cache_option"] = option
        self.object["_MiN_cache_path"] = str(path or "")

    @staticmethod
    def packed_positions(ranges, extra_vertices=0):
        """Keep grid samples first and aligned, followed by any label vertices."""
        offsets = []
        count = 0
        for values in ranges:
            offsets.append(count)
            count += (values.size + 2) // 3
        packed = np.zeros((count + extra_vertices, 3), dtype="f4")
        for offset, values in zip(offsets, ranges):
            start = offset * 3
            packed.reshape(-1)[start:start + values.size] = values
        return packed, offsets

    @staticmethod
    def pack_volume_data(holder, ranges: list[np.ndarray]) -> list[int]:
        """Update grid-only holders in place."""
        mesh = holder.data
        packed, offsets = Holder.packed_positions(ranges)
        count = len(packed)
        if count != len(mesh.vertices):
            if mesh.edges or mesh.polygons or mesh.shape_keys or any(
                    not attr.name.startswith(".") and attr.name not in {"position", "sharp_face"}
                    for attr in mesh.attributes):
                raise ValueError("Cannot resize a stream holder with custom geometry or attributes")

        if count < len(mesh.vertices):
            mesh.clear_geometry()
        if count > len(mesh.vertices):
            mesh.vertices.add(count - len(mesh.vertices))
        db.store_named_attribute(holder, packed, "position", atype="FLOAT_VECTOR", domain="POINT")
        return offsets

    def enable_packed_volume_data(self, enabled=True):
        if self.gn_mod is None:
            self.ensure_gn(packed=enabled)
            return
        if bool(self.object.get(self.PACKED)) == enabled:
            return
        mesh = self.object.data
        transform = self.SCENE_IMPORT_TRANSFORM_ATTRIBUTE
        labels = not enabled and "_MiN_label_slot" in mesh.attributes
        allowed = {"position", "sharp_face", transform}
        if labels:
            allowed.update({"oid", "_MiN_label_slot"})
        if (mesh.users > 1 or ((mesh.edges or mesh.polygons) and not labels) or mesh.shape_keys or
                (enabled and len(mesh.vertices) != 1) or any(
                    not attr.name.startswith(".") and attr.name not in allowed
                    for attr in mesh.attributes)):
            raise ValueError("Cannot switch storage on a shared or customized holder mesh")

        if enabled:
            # The disk holder stores one transform vector on its single point.
            # The packed holder keeps it on the object, independent of voxel count.
            if transform in mesh.attributes:
                mesh.attributes.remove(mesh.attributes[transform])
            self.object[self.PACKED] = True
        else:
            mesh.clear_geometry()
            mesh.vertices.add(1)
            mesh.vertices[0].co = (0., 0., 0.)
            del self.object[self.PACKED]
            self.store_named_attribute(vec3(self.object[transform]), transform)
        self.gn_mod.node_group = holder_node_group(packed=enabled)

    def extended_bounds(self, model):
        old_min, old_max, _ = self.dataset_intermediate_bbox
        low, high, _ = model.intermediate_bbox
        low, high = np.minimum(old_min, low), np.maximum(old_max, high)
        return low, high, high - low

    def set_data(self, dataset_model, *, bounds=None):
        self.object[self.DATASET_INTERMEDIATE_BBOX] = tuple(
            np.asarray(dataset_model.intermediate_bbox if bounds is None else bounds).ravel()
        )
        self.ensure_gn(packed=dataset_model.cache_option == "IN_RAM")
        mins, maxs, _ = self.dataset_intermediate_bbox
        set_modifier_input(self.gn_mod, "Dataset BBox Min", mins)
        set_modifier_input(self.gn_mod, "Dataset BBox Max", maxs)

        self.object[self.DATASET_INPUT_SCALE] = float(dataset_model.channels[0].data.unit)
        set_modifier_input(self.gn_mod, "Dataset Input Scale", self.object[self.DATASET_INPUT_SCALE])
        ensure_dataset_frame_animation(self.object, dataset_model, extend=bounds is not None)
        # Render-hidden holders can skip animation of the time request.
        # Packed holders output a single loose vertex, with no renderable faces.
        self.object.hide_render = REQUESTED_FRAME not in self.object

    def set_settings(self, dataset_model):
        self.object.display_type = 'WIRE'
        self.object.name = dataset_model.name
        self.object.rotation_euler = (0.0, 0.0, 0.0)

    def set_scene(self, scene_model):
        scene_world_scale, scene_import_offset = scene_model.import_placement(
            self.object[self.DATASET_INPUT_SCALE], self.dataset_intermediate_bbox)
        self.object[self.SCENE_IMPORT_TRANSFORM_ATTRIBUTE] = scene_model.import_transform
        if not self.object.get(self.PACKED):
            self.store_named_attribute(
                vec3(scene_model.import_transform),
                self.SCENE_IMPORT_TRANSFORM_ATTRIBUTE,
            )
        # Match Blender's location precision when undoing the previous offset.
        previous_scene_import_offset = np.asarray(
            self.object.get(self.SCENE_IMPORT_OFFSET, (0.0, 0.0, 0.0)),
            dtype=np.float32,
        )
        user_offset = np.asarray(self.object.location, dtype=float) - previous_scene_import_offset

        self.object.scale = (scene_world_scale,) * 3
        self.object.location = tuple(user_offset + scene_import_offset)

        self.object[self.SCENE_IMPORT_OFFSET] = tuple(scene_import_offset)
        set_modifier_input(self.gn_mod, "Scene World Scale Base", scene_world_scale)
        set_modifier_input(self.gn_mod, "Scene Output Scale", float(scene_model.output_scale))
        set_modifier_input(self.gn_mod, "Scene Import Transform", self.object[self.SCENE_IMPORT_TRANSFORM_ATTRIBUTE])

    @property
    def dataset_size(self):
        return self.dataset_extents * np.abs(self.object.matrix_world.to_scale())

    @property
    def dataset_intermediate_bbox(self):
        return np.asarray(self.object[self.DATASET_INTERMEDIATE_BBOX]).reshape(3, 3)

    @property
    def dataset_extents(self):
        return self.dataset_intermediate_bbox[2]

    def ensure_gn(self, *, packed=False):
        for modifier in self.object.modifiers:
            if modifier.type == "NODES" and modifier.name == "[Microscopy Nodes holder]":
                return modifier
        modifier = self.object.modifiers.new("[Microscopy Nodes holder]", "NODES")
        modifier.node_group = holder_node_group(packed=packed)
        if packed:
            self.object[self.PACKED] = True
        return modifier


class HolderBundle(CustomGeometryGroup):
    _name = HOLDER_INTERNAL_NODE_GROUP_NAME

    def __init__(
        self,
        geometry: InputGeometry = None,
        frame: InputInteger = 0,
        dataset_bbox_min: InputVector = (0.0, 0.0, 0.0),
        dataset_bbox_max: InputVector = (0.0, 0.0, 0.0),
        dataset_input_scale: InputFloat = 1.0,
        scene_world_scale_base: InputFloat = 1.0,
        scene_output_scale: InputFloat = 1.0,
        scene_import_transform: InputVector = (0.0, 0.0, 0.0),
    ):
        super().__init__(
            Geometry=geometry,
            Frame=frame,
            **{
                "Dataset BBox Min": dataset_bbox_min,
                "Dataset BBox Max": dataset_bbox_max,
                "Dataset Input Scale": dataset_input_scale,
                "Scene World Scale Base": scene_world_scale_base,
                "Scene Output Scale": scene_output_scale,
                "Scene Import Transform": scene_import_transform,
            },
        )

    _packed = False

    def _build_group(self, tree):
        tree._arrange = "simple"
        tree.tree.show_modifier_manage_panel = True
        inputs = _new_holder_inputs(tree)
        geometry = tree.outputs.geometry("Geometry")
        _build_holder_bundle_from_inputs(tree, inputs, geometry, self._packed)


class _PackedHolderBundle(HolderBundle):
    _name = HOLDER_INTERNAL_NODE_GROUP_NAME + " (Packed)"
    _packed = True


def _new_holder_inputs(tree):
    # The modifier receives the holder mesh only through its first input.
    return {
        "Geometry": tree.inputs.geometry("Geometry"),
        "Frame": tree.inputs.integer("Frame", 0),
        "Dataset BBox Min": tree.inputs.vector("Dataset BBox Min", hide_in_modifier=True),
        "Dataset BBox Max": tree.inputs.vector("Dataset BBox Max", hide_in_modifier=True),
        "Dataset Input Scale": tree.inputs.float("Dataset Input Scale", default_value=1.0, hide_in_modifier=True),
        "Scene World Scale Base": tree.inputs.float("Scene World Scale Base", default_value=1.0, hide_in_modifier=True),
        "Scene Output Scale": tree.inputs.float("Scene Output Scale", default_value=1.0, hide_in_modifier=True),
        "Scene Import Transform": tree.inputs.vector("Scene Import Transform", hide_in_modifier=True),
    }


def _build_holder_bundle_from_inputs(tree, inputs, geometry, packed):

    extents = g.VectorMath.subtract(
        vector=inputs["Dataset BBox Max"],
        vector_001=inputs["Dataset BBox Min"],
    ).o.vector
    transform = inputs["Scene Import Transform"]
    centered = g.VectorMath.scale(
        vector=g.VectorMath.multiply(vector=transform, vector_001=extents).o.vector,
        scale=-1.0,
    ).o.vector
    offset = g.Switch.vector(
        switch=g.Math.greater_than(g.VectorMath.length(vector=transform).o.value, 0.0).o.value,
        false=inputs["Dataset BBox Min"],
        true=centered,
    ).o.output
    scene_import_offset = g.VectorMath.scale(
        vector=offset, scale=inputs["Scene World Scale Base"],
    ).o.vector

    bundle_values = {
        **inputs,
        "Dataset BBox Extents": extents,
        "Scene Import Offset": scene_import_offset,
    }

    items = {name: bundle_values[name] for _, name in HOLDER_BUNDLE_ITEMS}
    visible = inputs["Geometry"]
    if packed:
        # Keep intensity coordinates out of the evaluated bounds and viewport.
        items["Packed Volume Data"] = visible
        visible = g.MeshLine(count=1).o.mesh
    combine = g.CombineBundle(items, define_signature=True)
    g.SetGeometryBundle(
        geometry=visible,
        bundle=combine.o.bundle,
    ).o.geometry >> geometry


def holder_node_group(*, packed=False):
    name = HOLDER_NODE_GROUP_NAME + (" (Packed)" if packed else "")
    node_group = bpy.data.node_groups.get(name)
    if node_group is not None and node_group.get("builder") == HOLDER_NODE_GROUP_BUILDER:
        # Keep socket identifiers (including animated Frame) in existing files.
        inputs = [s for s in node_group.interface.items_tree
                  if s.item_type == "SOCKET" and s.in_out == "INPUT"]
        if inputs and inputs[0].name == "Frame":
            geometry = next(s for s in inputs if s.name == "Geometry")
            node_group.interface.move(geometry, 0)
        return node_group
    if node_group is not None:
        bpy.data.node_groups.remove(node_group, do_unlink=True)

    with TreeBuilder.geometry(name, arrange="simple") as tree:
        _build_holder_outer_group(tree, packed)

    tree.tree["builder"] = HOLDER_NODE_GROUP_BUILDER
    return tree.tree


def _build_holder_outer_group(tree, packed):
    tree.tree.show_modifier_manage_panel = True

    inputs = _new_holder_inputs(tree)
    geometry = tree.outputs.geometry("Geometry")
    group_input = tree._input_node()
    group_output = tree._output_node()
    group_input.hide = True
    group_output.hide = True

    group = _PackedHolderBundle if packed else HolderBundle
    holder = group(
        geometry=inputs["Geometry"],
        frame=inputs["Frame"],
        dataset_bbox_min=inputs["Dataset BBox Min"],
        dataset_bbox_max=inputs["Dataset BBox Max"],
        dataset_input_scale=inputs["Dataset Input Scale"],
        scene_world_scale_base=inputs["Scene World Scale Base"],
        scene_output_scale=inputs["Scene Output Scale"],
        scene_import_transform=inputs["Scene Import Transform"],
    ).props(label="Holder", width=220, hide=True)
    holder.node.name = "Holder"
    holder.o.geometry >> geometry
