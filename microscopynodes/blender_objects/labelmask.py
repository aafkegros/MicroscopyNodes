from nodebpy import TreeBuilder, shader as s

from .base import MeshChannelObject
from ..handle_blender_structs.min_keys import min_keys
from ..min_nodes.shader_nodes import set_color_ramp_from_ch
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
        metadata = ch.import_for(self.min_type).metadata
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

    def update_material(self, mat, ch):
        try:
            metadata = ch.import_for(self.min_type).metadata
            nodes =  mat.node_tree.nodes
            color_lut = nodes.get(f'[color_lut_{ch.identifier}]')
            remap = nodes.get(f'[remap_oid_{ch.identifier}]')
            idnode = nodes.get(f'[oid_{ch.identifier}]')
            set_color_ramp_from_ch(ch, color_lut)
            if idnode is not None:
                idnode.attribute_type = 'INSTANCER'
            if remap is not None and color_lut is not None:
                if 'max' in metadata:
                    remap.inputs.get('# Objects').default_value = metadata['max']
                remap.inputs.get('Revolving Colormap').default_value = (color_lut.color_ramp.interpolation == 'CONSTANT')
                remap.inputs.get('# Colors').default_value = max(len(color_lut.color_ramp.elements), 5)
            princ = mat.node_tree.nodes.get(f"[{ch.identifier}] principled")
            if princ is not None and ch.viz.emission and princ.inputs[29].default_value == 0.0:
                princ.inputs[29].default_value = 0.5
            elif princ is not None and not ch.viz.emission and princ.inputs[29].default_value == 0.5:
                princ.inputs[29].default_value = 0
        except Exception as e:
            print(e)
            pass
        return
