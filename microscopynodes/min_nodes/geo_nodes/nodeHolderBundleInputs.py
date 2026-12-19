from typing import TYPE_CHECKING

from nodebpy import geometry as g
from nodebpy.builder import (
    CustomGeometryGroup, FloatSocket, IntegerSocket, ObjectSocket, SocketAccessor, VectorSocket,
)
from nodebpy.types import InputObject

HOLDER_BUNDLE_ITEMS = (
    ("INT", "Frame"),
    ("VECTOR", "Dataset BBox Min"),
    ("VECTOR", "Dataset BBox Max"),
    ("VECTOR", "Dataset BBox Extents"),
    ("FLOAT", "Dataset Input Scale"),
    ("FLOAT", "Scene World Scale Base"),
    ("FLOAT", "Scene Output Scale"),
    ("VECTOR", "Scene Import Offset"),
    ("VECTOR", "Scene Import Transform"),
)


class HolderBundleInputs(CustomGeometryGroup):
    """Read frame, bounds and spatial calibration from the microscopy holder."""

    _name = "Holder Bundle Inputs"

    class _Inputs(SocketAccessor):
        holder: ObjectSocket

    class _Outputs(SocketAccessor):
        frame: IntegerSocket
        dataset_bbox_min: VectorSocket
        dataset_bbox_max: VectorSocket
        dataset_bbox_extents: VectorSocket
        dataset_input_scale: FloatSocket
        scene_world_scale_base: FloatSocket
        scene_output_scale: FloatSocket
        scene_import_offset: VectorSocket
        scene_import_transform: VectorSocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(self, holder: InputObject = None):
        super().__init__(Holder=holder)

    def _build_group(self, tree):
        tree._arrange = "simple"

        tree.tree.show_modifier_manage_panel = True

        holder = tree.inputs.object("Holder")
        _new_bundle_outputs(tree)

        object_info = g.ObjectInfo(object=holder)
        bundle = g.GetGeometryBundle(geometry=object_info.o.geometry)
        separate = g.SeparateBundle(bundle=bundle.o.bundle, define_signature=True)

        for socket_type, name in HOLDER_BUNDLE_ITEMS:
            separate.node.bundle_items.new(socket_type, name)

        group_output = tree._output_node()
        for _, name in HOLDER_BUNDLE_ITEMS:
            tree.tree.links.new(separate.node.outputs[name], group_output.inputs[name])


def _new_bundle_outputs(tree):
    tree.outputs.integer("Frame")
    tree.outputs.vector("Dataset BBox Min")
    tree.outputs.vector("Dataset BBox Max")
    tree.outputs.vector("Dataset BBox Extents")
    tree.outputs.float("Dataset Input Scale")
    tree.outputs.float("Scene World Scale Base")
    tree.outputs.float("Scene Output Scale")
    tree.outputs.vector("Scene Import Offset")
    tree.outputs.vector("Scene Import Transform")
