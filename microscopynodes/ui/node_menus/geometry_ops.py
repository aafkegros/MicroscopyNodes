import bpy
from bpy.props import StringProperty
from bpy.types import Operator


def draw_groups(layout, groups):
    for group in groups:
        operator = layout.operator("microscopynodes.add_geometry_node_group", text=group._name)
        operator.node_name = group._name


def _object_parent_holder(context):
    from ...importing.reload import poll_holder

    obj = getattr(context, "object", None) or getattr(
        context.view_layer.objects, "active", None
    )
    parent = getattr(obj, "parent", None)
    if parent is not None and poll_holder(context.scene, parent):
        return parent
    return None


def _set_holder_input(context, holder_input):
    holder_input.hide_value = False
    parent_holder = _object_parent_holder(context)
    if parent_holder is not None:
        holder_input.default_value = parent_holder
        holder_input.hide = True
        return

    if context.scene.MiN_reload is not None:
        holder_input.default_value = context.scene.MiN_reload


def _initialize_import(node):
    """Reserve a pending slot only inside a managed holder's own tree."""
    from ...dataset import Dataset
    from ...importing.pipeline import _reserved_slots
    from ...nodes.geometry.builders import _show_import_controls

    from ...objects.multichannel import local_name
    from ...importing.reload import poll_holder
    from ...blender.modifiers import get_min_gn

    scene = bpy.context.scene
    owners = [obj for obj in scene.objects if local_name(obj) is not None
              and get_min_gn(obj).node_group == node.id_data and poll_holder(scene, obj.parent)]
    if len(owners) != 1:
        node.inputs["Holder"].default_value = None
        node.import_error = ("Make this object’s node tree single-user, then add the import again."
                             if owners else "Select a dataset object and add the import in its modifier tree.")
        return
    holder = owners[0].parent
    node.inputs["Holder"].default_value = holder
    dataset = Dataset.from_holder(holder)
    slot = max(_reserved_slots(dataset), default=-1) + 1
    node["_MiN_source_id"] = f"ch_id{slot}"
    node["_MiN_unloaded"] = True
    if "Mesher" in node.inputs:
        from ..preferences import addon_preferences
        node.mesher = addon_preferences().label_mesher
    node.cache_option = holder.get("_MiN_cache_option", "IN_RAM")
    node.cache_path = holder.get("_MiN_cache_path", "")
    if node.cache_option != "IN_RAM":
        node["resolution"] = 0
    _show_import_controls(node)


class MIN_OT_Add_Geometry_Node_Group(Operator):
    """Add Microscopy Nodes geometry node group."""

    bl_idname = "microscopynodes.add_geometry_node_group"
    bl_label = "Add Microscopy Nodes Geometry Node"
    bl_options = {"REGISTER", "UNDO"}

    node_name: StringProperty(name="Node", default="", subtype="NONE")  # type: ignore

    def execute(self, context):
        from ...nodes import GEOMETRY_GROUPS
        from ...nodes.geometry import ImportMicroscopyVolume, ImportMicroscopyMeshes, MaskGrid
        from ...nodes.geometry.import_node import MicroscopyVolumeNode, MicroscopyLabelmaskNode

        group = GEOMETRY_GROUPS.get(self.node_name)
        if group is None:
            self.report({"ERROR"}, message=f"Unknown Microscopy Nodes group: {self.node_name}")
            return {"CANCELLED"}

        try:
            custom = {ImportMicroscopyVolume: MicroscopyVolumeNode, ImportMicroscopyMeshes: MicroscopyLabelmaskNode}.get(group)
            node_type = custom.bl_idname if custom else "GeometryNodeGroup"
            bpy.ops.node.add_node("INVOKE_DEFAULT", type=node_type, use_transform=True)
            node = context.active_node
            if node is None or node.bl_idname != node_type:
                raise RuntimeError("No active node created")
            if not custom:
                node.node_tree = group.create_group()
            holder_input = node.inputs.get("Holder")
            if holder_input is not None and not custom:
                _set_holder_input(context, holder_input)
            if group is MaskGrid:
                node.width = node.node_tree.default_group_node_width
            node.show_options = bool(custom)
            node.name = node.node_tree.name
            if custom:
                _initialize_import(node)
        except (AttributeError, RuntimeError, TypeError):
            self.report(
                {"ERROR"},
                message="Failed to add node. Ensure you are in a geometry node tree.",
            )
            return {"CANCELLED"}

        return {"FINISHED"}


CLASSES = [MIN_OT_Add_Geometry_Node_Group]
