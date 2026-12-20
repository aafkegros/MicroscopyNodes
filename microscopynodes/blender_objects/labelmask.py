from nodebpy.builder import GeometrySocket

from .base import MeshChannelObject
from ..handle_blender_structs.min_keys import min_keys
from ..nodes.shader.builders import mesh_branch


class LabelmaskObject(MeshChannelObject):
    min_type = min_keys.LABELMASK
    gn_frame_label = "Labelmask"
    frame_color = (0.663, 0.506, 0.663)
    blend_method = "BLEND"

    def _from_import(self, viz, socket, defaults):
        return self.add_channel(viz.name, mesh=GeometrySocket(socket), shader=viz.mesh_shader,
                                _defaults=defaults)

    def build_shader(self, frame, name, identifier, slot, metadata, style):
        return mesh_branch(frame, name=name, identifier=identifier, slot=slot, style=style,
                           label_count=metadata.get("max", 1))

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
