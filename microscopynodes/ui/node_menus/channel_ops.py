"""Shader Editor actions for managed channel materials."""
import bpy
from bpy.types import Operator


def channel_target(context):
    """Read the active bundle and material without writing IDs while drawing menus."""
    from ...blender.modifiers import get_min_gn
    from ...objects.multichannel import local_name

    obj = getattr(context, "object", None)
    if obj is None or local_name(obj) is None:
        return None
    bundle = get_min_gn(obj).node_group.nodes.get("Channel Bundle")
    materials = obj.data.materials
    if bundle is None or not materials or not materials[0]:
        return None
    tree = materials[0].node_tree
    if tree is None or tree.nodes.get("Add Shaders") is None:
        return None
    # A pinned editor or an open subgroup may be showing a different tree.
    if getattr(context.space_data, "edit_tree", tree) != tree:
        return None
    return bundle, tree


class MIN_OT_Add_Channel_Shader(Operator):
    """Connect a default shader for an existing channel without changing its geometry."""

    bl_idname = "microscopynodes.add_channel_shader"
    bl_label = "Add Channel Shader"
    bl_options = {"REGISTER", "UNDO"}

    socket_id: bpy.props.StringProperty(options={"HIDDEN"})  # type: ignore[valid-type]
    object_uid: bpy.props.IntProperty(options={"HIDDEN"})  # type: ignore[valid-type]

    @classmethod
    def poll(cls, context):
        return channel_target(context) is not None

    def execute(self, context):
        from ...nodes.shader import builders
        from ...objects.channels import branch_for_input

        bundle, tree = channel_target(context)
        target = next((s for s in bundle.inputs if s.identifier == self.socket_id), None)
        if (context.object.session_uid != self.object_uid or target is None
                or target.type not in {"VALUE", "GEOMETRY"}):
            self.report({"WARNING"}, "The selected channel is no longer available")
            return {"CANCELLED"}
        if branch_for_input(tree, target) is not None:
            self.report({"WARNING"}, "This channel already has a shader")
            return {"CANCELLED"}
        try:
            combined = builders.ensure_combiner(tree, volume=target.type == "VALUE")
            builders.add_branch(combined, target)
        except ValueError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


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

    @classmethod
    def poll(cls, context):
        return channel_target(context) is not None

    def execute(self, context):
        from ...models import MeshShader, VolumeShader
        from ...objects.multichannel import MultiChannelObject

        try:
            obj = MultiChannelObject(context.object)
            channels = obj.channels
            index = len(channels)
            while f"Channel {index}" in channels:
                index += 1
            style = VolumeShader() if self.kind == "GRID" else MeshShader()
            obj._add_channel(f"Channel {index}", socket=None, shader=style)
        except ValueError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}
