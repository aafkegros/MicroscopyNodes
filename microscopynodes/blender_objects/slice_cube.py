import bpy
from nodebpy import TreeBuilder, shader as s
import numpy as np

from .base import MiNObject
from ..handle_blender_structs.min_keys import min_keys


class SliceCubeObject(MiNObject):
    min_type = min_keys.SLICECUBE

    def _init_obj(self):
        super()._init_obj()
        slicecube = self.object
        slicecube.name = "slice cube"

        bpy.ops.object.modifier_add(type='NODES')
        slicecube.modifiers[-1].name = "[Microscopy Nodes slicecube]"

        mat = bpy.data.materials.new('Slice Cube')
        mat.blend_method = "HASHED"
        mat.use_nodes = True
        mat.node_tree.nodes.clear()
        with TreeBuilder.shader(mat.node_tree, arrange="simple", split_inputs=False):
            s.MaterialOutput(surface=s.PrincipledBSDF(alpha=0.0))
        slicecube.data.materials.append(mat)
        return slicecube

    def set_settings(self, dataset_model):
        initialize = self.object.parent is None
        _, _, dataset_extents = dataset_model.intermediate_bbox
        if initialize:
            self.object.location = dataset_extents / 2.0
            self.object.scale = np.maximum(dataset_extents / 2.0 + 1e-5, 1e-5)
        self.object.display_type = 'BOUNDS'
