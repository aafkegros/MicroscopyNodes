import bpy
from databpy import BlenderObject

from ..handle_blender_structs.min_keys import min_keys
from ..handle_blender_structs.node_handling import get_min_gn


class MiNObject(BlenderObject):
    min_type: min_keys

    @property
    def exists(self) -> bool:
        """Return true for an initialized object. Lazy wrappers override this to check the scene."""
        return True

    def __init__(self, obj=None):
        super().__init__(obj)
        if obj is None:
            self._init_obj()

    def _init_obj(self):
        bpy.ops.mesh.primitive_cube_add()
        self.object = bpy.context.view_layer.objects.active
        self.object.name = self.min_type.name.lower()

    def _ensure_material_slot(self, mat, slot_index=0):
        materials = self.object.data.materials
        if any(slot == mat for slot in materials if slot is not None):
            return mat
        if len(materials) > slot_index and materials[slot_index] is None:
            materials[slot_index] = mat
            return mat
        materials.append(mat)
        return mat

    @property
    def gn_mod(self) -> bpy.types.NodesModifier:
        """The Geometry Nodes modifier managed by Microscopy Nodes."""
        return get_min_gn(self.object)

    @property
    def node_group(self) -> bpy.types.GeometryNodeTree:
        """Underlying Blender node group."""
        modifier = self.gn_mod
        return modifier.node_group if modifier else None
