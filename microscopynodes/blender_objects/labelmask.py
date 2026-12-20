from nodebpy import TreeBuilder, shader as s

from .base import MeshChannelObject
from ..handle_blender_structs.min_keys import min_keys
from ..nodes.shader import RemapObjectID

class LabelmaskObject(MeshChannelObject):
    min_type = min_keys.LABELMASK
    gn_frame_label = "Labelmask"
    frame_color = (0.663, 0.506, 0.663)

    def init_shader(self, mat):
        super().init_shader(mat)
        mat.blend_method = "BLEND"
        return

    def init_channel_shader(self, mat, ch):
        super().init_channel_shader(mat, ch)
        metadata = ch.metadata
        nodes = mat.node_tree.nodes
        y_offset = -self.shader_y_step * ch.slot
        frame = nodes[f"[frame_{ch.identifier}]"]
        color_lut = nodes[f"[color_lut_{ch.identifier}]"]

        with TreeBuilder.shader(mat.node_tree, arrange=None, split_inputs=False) as tree:
            oid = s.Attribute(attribute_name="oid", attribute_type="INSTANCER")
            oid.node.name = f"[oid_{ch.identifier}]"
            oid.node.location = (-760, y_offset - 35)
            oid.node.parent = frame
            remap = RemapObjectID(value=oid.o.factor, objects=metadata["max"])
            remap.node.name = f"[remap_oid_{ch.identifier}]"
            remap.node.location = (-420, y_offset - 35)
            remap.node.parent = frame
            tree.link(remap.o.fac, color_lut.inputs[0])

    def update_material(self, branch, ch, viz):
        super().update_material(branch, ch, viz)
        if "label_mesh" not in ch.products:
            return
        metadata = ch.products["label_mesh"].metadata
        try:
            remap = branch._node("remap_oid")
        except KeyError:
            return
        if "max" in metadata:
            remap.inputs["# Objects"].default_value = metadata["max"]
