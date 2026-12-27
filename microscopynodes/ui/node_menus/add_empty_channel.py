import bpy
from bpy.types import Operator


class MIN_OT_Add_Empty_Channel(Operator):
    """Add an empty channel shader to the active Microscopy Nodes object."""

    bl_idname = "microscopynodes.add_empty_channel"
    bl_label = "Add Empty Channel"
    bl_options = {"REGISTER", "UNDO"}

    kind: bpy.props.EnumProperty(  # type: ignore[valid-type]
        name="Channel Type",
        items=[("GRID", "Volume", "Float grid channel"), ("MESH", "Mesh", "Geometry channel")],
        default="GRID",
    )

    def execute(self, context):
        from ...data_model import MeshShader, VolumeShader
        from ...blender_objects.multichannel import MultiChannelObject, local_name

        obj = context.object
        if obj is None or local_name(obj) is None:
            self.report({"ERROR"}, "Select a Microscopy Nodes channel object")
            return {"CANCELLED"}

        try:
            min_object = MultiChannelObject(obj)
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        material = min_object._add_material()
        if not material.node_tree or material.node_tree.nodes.get("Add Shaders") is None:
            self.report({"ERROR"}, "This material has no managed Add Shaders node")
            return {"CANCELLED"}

        channels = min_object.channels
        index = len(channels)
        while f"Channel {index}" in channels:
            index += 1
        style = VolumeShader() if self.kind == "GRID" else MeshShader()
        min_object._add_channel(f"Channel {index}", socket=None, shader=style)
        return {"FINISHED"}
