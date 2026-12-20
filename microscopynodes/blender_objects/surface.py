from nodebpy import TreeBuilder, geometry as g
from nodebpy.builder import FloatSocketGrid

from .editing import _GridImport
from .base import MeshChannelObject
from ..handle_blender_structs.node_handling import get_socket
from ..handle_blender_structs.min_keys import min_keys


class SurfaceObject(_GridImport, MeshChannelObject):
    min_type = min_keys.SURFACE
    gn_frame_label = "Surface"
    frame_color = (0.506, 0.663, 0.506)

    def init_shader(self, mat):
        super().init_shader(mat)
        mat.blend_method = "HASHED"
        return

    def process_import(self, ch, masked_grid, x, y):
        with TreeBuilder.geometry(self.node_group, arrange=None, split_inputs=False):
            mesher = g.GridToMesh(grid=FloatSocketGrid(masked_grid), threshold=ch.products["grid"].metadata["threshold"])
            mesher.node.name = f"GRID_TO_MESH_{ch.identifier}"
            mesher.node.location = (x + 750, y)
        self.frame_gn_nodes([mesher.node])
        return mesher.o.mesh.socket

    def add_ch_to_gn(self, ch, viz, metadata):
        channel = super().add_ch_to_gn(ch, viz, metadata)
        channel.expose_input("Threshold", channel.mesh.node.inputs["Threshold"], min_value=0., max_value=1.001)
        return channel

    def update_gn(self, ch):
        for i in range(4):
            socket = get_socket(self.node_group, ch, min_type='VOXEL_SIZE', internal_append=str(i))
            if socket is not None:
                self.node_group.interface.remove(item=socket)
        return
