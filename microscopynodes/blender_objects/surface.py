from nodebpy.builder import FloatSocketGrid

from .editing import _GridImport
from .base import MeshChannelObject
from ..handle_blender_structs.node_handling import get_socket
from ..handle_blender_structs.min_keys import min_keys
from ..nodes.geometry.builders import grid_to_mesh


class SurfaceObject(_GridImport, MeshChannelObject):
    min_type = min_keys.SURFACE
    gn_frame_label = "Surface"
    frame_color = (0.506, 0.663, 0.506)
    blend_method = "HASHED"

    def _from_import(self, viz, socket, defaults):
        mesher = grid_to_mesh(FloatSocketGrid(socket), identifier=defaults.identifier,
                              threshold=defaults.metadata["threshold"])
        channel = self.add_channel(viz.name, mesh=mesher.o.mesh, shader=viz.mesh_shader, _defaults=defaults)
        channel.expose_input("Threshold", mesher.i.threshold, min_value=0., max_value=1.001)
        return channel

    def update_gn(self, ch):
        for i in range(4):
            socket = get_socket(self.node_group, ch, min_type='VOXEL_SIZE', internal_append=str(i))
            if socket is not None:
                self.node_group.interface.remove(item=socket)
        return
