import bpy
from bpy.types import Operator

from ...handle_blender_structs.min_keys import min_keys


def _object_type(obj):
    for modifier in obj.modifiers:
        if modifier.type != "NODES" or "Microscopy Nodes" not in modifier.name:
            continue
        return next(
            (
                key
                for key in (min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK)
                if key.name.lower() in modifier.name.lower()
            ),
            None,
        )
    return None


class MIN_OT_Add_Empty_Channel(Operator):
    """Add an empty channel shader to the active Microscopy Nodes object."""

    bl_idname = "microscopynodes.add_empty_channel"
    bl_label = "Add Empty Channel"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from ...blender_objects.factories import MinObjectFactory

        obj = context.object
        object_type = _object_type(obj) if obj is not None else None
        if object_type is None:
            self.report({"ERROR"}, "Select a volume, surface, or labelmask object")
            return {"CANCELLED"}

        min_object = MinObjectFactory(object_type, obj=obj)
        material = min_object.add_material()
        if not material.node_tree or material.node_tree.nodes.get("Add Shaders") is None:
            self.report({"ERROR"}, "This material has no managed Add Shaders node")
            return {"CANCELLED"}

        channels = min_object.bundle
        index = len(channels)
        while f"Channel {index}" in channels:
            index += 1
        min_object._add_channel(f"Channel {index}", socket=None)
        return {"FINISHED"}
