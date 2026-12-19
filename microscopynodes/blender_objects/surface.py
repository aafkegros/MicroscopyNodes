import bpy
from nodebpy import TreeBuilder, geometry as g
from nodebpy.builder import FloatSocket, FloatSocketGrid

from .editing import _GridImport
from .base import MeshChannelObject
from ..handle_blender_structs.node_handling import get_socket, group_input_output_for_socket, new_socket, set_modifier_input_socket
from ..handle_blender_structs.min_keys import min_keys
from ..min_nodes.shader_nodes import set_color_ramp_from_ch


class SurfaceObject(_GridImport, MeshChannelObject):
    min_type = min_keys.SURFACE
    gn_frame_label = "Surface"
    frame_color = (0.506, 0.663, 0.506)

    def init_shader(self, mat):
        super().init_shader(mat)
        mat.blend_method = "HASHED"
        return

    def process_import(self, ch, masked_grid, x, y):
        nodes = self.node_group.nodes
        threshold_socket = new_socket(self.node_group, ch, 'NodeSocketFloat', min_type='THRESHOLD')
        threshold_socket.min_value = 0.0
        threshold_socket.max_value = 1.001
        threshold_socket.attribute_domain = 'POINT'

        set_modifier_input_socket(self.gn_mod, threshold_socket, ch.import_for(self.min_type).metadata['threshold'])
        threshold = group_input_output_for_socket(nodes.get('Group Input'), threshold_socket)

        with TreeBuilder.geometry(self.node_group, arrange=None, split_inputs=False):
            mesher = g.GridToMesh(grid=FloatSocketGrid(masked_grid), threshold=FloatSocket(threshold))
            mesher.node.name = f"GRID_TO_MESH_{ch.identifier}"
            mesher.node.location = (x + 750, y)
        self.frame_gn_nodes([mesher.node])
        return mesher.o.mesh.socket

    def update_gn(self, ch):
        for i in range(4):
            socket = get_socket(self.node_group, ch, min_type='VOXEL_SIZE', internal_append=str(i))
            if socket is not None:
                self.node_group.interface.remove(item=socket)
        return


    def update_material(self, mat, ch):
        try:
            princ = mat.node_tree.nodes.get(f"[{ch.identifier}] principled")
            colornode = mat.node_tree.nodes.get(f"[color_lut_{ch.identifier}]")
            set_color_ramp_from_ch(ch, colornode)
            if princ is not None and ch.viz.emission and princ.inputs[29].default_value == 0.0:
                princ.inputs[29].default_value = 0.5
            elif princ is not None and not ch.viz.emission and princ.inputs[29].default_value == 0.5:
                princ.inputs[29].default_value = 0
        except Exception as e:
            print(e, 'in update surface shader')
            pass
        return
