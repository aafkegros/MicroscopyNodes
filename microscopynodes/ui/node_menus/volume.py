"""Controls and explicit jobs for one volume or label import in the Geometry Nodes editor."""
from time import monotonic
from textwrap import wrap

import bpy
from bpy.app.handlers import persistent

from ...importing import node_updates
from ...streaming import handlers
from ...importing.pipeline import apply_import
from ...objects.sources import binding_id
from ...blender.constants import CACHE_OPTIONS
from ...nodes.geometry.import_node import CustomImport
from ...nodes.geometry.utilities._import_access import is_bound, is_ram
from ..operators import ImportOperator
from ..preferences import addon_preferences


# Only debounce deadlines live here. Resolve the current node and settings in Blender
# after the edit, so deletion or undo cannot leave us holding an invalid RNA object.
_deadlines: dict[tuple[int, int], float] = {}


@persistent
def clear_edits(*_):
    _deadlines.clear()
    if bpy.app.timers.is_registered(_flush_edits):
        bpy.app.timers.unregister(_flush_edits)


def queue_ram_edit(node):
    key = node.id_data.session_uid, node.as_pointer()
    _deadlines.pop(key, None)
    if node.cache_option != "IN_RAM" or not node.file_path or "_MiN_source_id" not in node:
        return
    if node.requested_settings == node.applied_settings:
        return
    _deadlines[key] = monotonic() + .3
    if not bpy.app.timers.is_registered(_flush_edits):
        bpy.app.timers.register(_flush_edits, first_interval=.3)


def _flush_edits():
    context = bpy.context
    wm = context.window_manager
    if not _deadlines:
        return None
    if not wm.windows or wm.MiN_load_running or bpy.app.is_job_running("RENDER"):
        return .1
    key = min(_deadlines, key=_deadlines.get)
    delay = _deadlines[key] - monotonic()
    if delay > 0:
        return delay
    del _deadlines[key]
    uid, pointer = key
    tree = next((t for t in bpy.data.node_groups if t.session_uid == uid), None)
    node = next((n for n in tree.nodes if n.as_pointer() == pointer), None) if tree else None
    if (isinstance(node, CustomImport) and node.cache_option == "IN_RAM"
            and node.file_path and node.requested_settings != node.applied_settings):
        try:
            with context.temp_override(window=context.window or wm.windows[0], microscopy_import=node):
                bpy.ops.microscopynodes.apply_import()
        except RuntimeError as error:
            if not node.import_error:
                node.import_error = str(error)
    return .05 if _deadlines else None


def _target(context):
    return getattr(context, "microscopy_import", None) or getattr(context, "active_node", None)


class MIN_OT_Refresh_Import(bpy.types.Operator):
    """Read channel and scale choices without changing the displayed data"""
    bl_idname = "microscopynodes.refresh_import"
    bl_label = "Refresh Source Metadata"
    bl_options = {"UNDO"}

    def execute(self, context):
        node = _target(context)
        if not isinstance(node, CustomImport):
            return {'CANCELLED'}
        try:
            node_updates.refresh_choices(node)
        except Exception as error:
            node.import_error = str(error)
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class MIN_OT_Apply_Import(ImportOperator, bpy.types.Operator):
    """Apply the selected import's settings without rebuilding its output channels"""
    bl_idname = "microscopynodes.apply_import"
    bl_label = "Apply Import Settings"
    bl_options = {"UNDO"}

    # A modal job has one initiating node, even when the editor selection changes.
    running_node = None

    reload: bpy.props.BoolProperty(name="Reload Source", default=False, options={'SKIP_SAVE'})  # type: ignore[valid-type]

    @classmethod
    def poll(cls, context):
        return isinstance(_target(context), CustomImport) and not context.window_manager.MiN_load_running

    def _request(self, context):
        self.target = _target(context)
        self.target.import_error = ""
        request = node_updates.settings_request(self.target, reload=self.reload)
        self.settings = self.target.requested_settings
        type(self).running_node = self.target.as_pointer()
        return request

    def _cleanup(self, context):
        type(self).running_node = None
        super()._cleanup(context)

    def _finish(self, context):
        if self.target.requested_settings != self.settings:
            self._cleanup(context)
            return {'CANCELLED'}
        apply_import(self.job, context=context)
        self._cleanup(context)
        return {'FINISHED'}

    def _failed(self, context, error):
        try:
            self.target.import_error = str(error)
        except (AttributeError, ReferenceError):
            pass
        return super()._failed(context, error)


def _actions(layout, node):
    layout.context_pointer_set("microscopy_import", node)
    if node.cache_option != "IN_RAM":
        layout.operator("microscopynodes.apply_import", icon="CHECKMARK").reload = False
    layout.operator("microscopynodes.apply_import", text="Reload Source", icon="FILE_REFRESH").reload = True
    if is_ram(node):
        layout.operator("microscopynodes.restart_reader", text="Restart RAM Reader")


def context_menu(self, context):
    node = getattr(context, "active_node", None)
    if isinstance(node, CustomImport):
        self.layout.separator()
        _actions(self.layout, node)


def _storage(node, context, layout):
    if node.cache_option == "IN_RAM":
        prefs = addon_preferences(context)
        if isinstance(prefs, bpy.types.AddonPreferences):
            layout.prop(prefs, "ram_limit_mib")
            layout.column(align=True).prop(prefs, "ram_loading", expand=True)
            layout.prop(prefs, "ram_view", text="Shared culling")
            layout.prop(prefs, "ram_slice_cube", text="Shared slice culling")
        else:
            layout.label(text=f"Streaming Data Budget: {prefs.ram_limit_mib} MiB")
    elif node.cache_option == "PATH":
        layout.prop(node, "cache_path", text="")
    elif node.cache_option == "WITH_PROJECT" and not bpy.data.filepath:
        layout.label(text="Save the project first", icon="INFO")
    else:
        from ...io.cache.generate import channel_cache_path
        path = channel_cache_path(node.cache_option, "", node.file_path)
        if node.requested_settings == node.applied_settings:
            root = node.inputs["cache_dir"].default_value
            path = bpy.path.abspath(f"{root}/{node.inputs['dataset_hash'].default_value}")
        layout.label(text=path, icon="FILE_FOLDER")


def draw_import(node, context, layout):
    layout.context_pointer_set("microscopy_import", node)
    row = layout.row(align=True)
    row.prop(node, "file_path", text="")
    row.operator("microscopynodes.refresh_import", text="", icon="FILE_REFRESH")
    if node.file_path.startswith("array://"):
        layout.label(text="Session array", icon="INFO")
    if not node.file_path:
        layout.label(text="Choose a file or URL", icon="INFO")
    elif node.file_path != node.get("_MiN_menu_path"):
        if node.cache_option != "IN_RAM":
            layout.label(text="Refresh source metadata", icon="INFO")
    else:
        layout.prop(node, "channel")
        layout.prop(node, "resolution")
    layout.prop(node, "cache_option")
    if "Mesher" in node.inputs:
        from ..labelmask import draw_meshing
        draw_meshing(layout, node, node.cache_option)
    layout.prop(node, "show_storage", emboss=False,
                icon="TRIA_DOWN" if node.show_storage else "TRIA_RIGHT")
    if node.show_storage:
        _storage(node, context, layout)
    replacing = (context.window_manager.MiN_load_running
                 and MIN_OT_Apply_Import.running_node == node.as_pointer())
    if is_ram(node):
        stream = handlers.stream_for_holder(node.inputs["Holder"].default_value)
        if not stream:
            layout.operator("microscopynodes.restart_reader", icon="FILE_REFRESH")
        if stream:
            if binding_id(node) in stream.unavailable:
                layout.label(text="Showing saved data", icon="INFO")
                layout.operator("microscopynodes.restart_reader", icon="FILE_REFRESH")
            for c in stream.channels:
                if node in c.nodes:
                    status = stream.loading_status(c)
                    if replacing or handlers.reader_stopped():
                        status = f"Showing · {c.scale_label}" if c.scale_label else ""
                    for line in status.splitlines():
                        for part in wrap(line, max(20, int((node.width - 24) / 7.5))):
                            layout.label(text=part)
                    if c.error:
                        layout.label(text=c.error, icon="ERROR")
                    break
    if node.import_error:
        layout.label(text=node.import_error, icon="ERROR")
    if "_MiN_source_id" not in node:
        if not node.import_error:
            layout.label(text="Add inside a dataset object", icon="INFO")
    elif context.window_manager.MiN_load_running:
        if replacing:
            for line in (context.scene.MiN_progress_str or "Loading…").splitlines():
                for part in wrap(line, max(20, int((node.width - 44) / 7.5))):
                    layout.label(text=part, icon="TIME")
            layout.operator("microscopynodes.cancel_load", text="Cancel", icon="CANCEL")
    elif node.file_path and node.requested_settings != node.applied_settings:
        if is_bound(node):
            option = node.applied_settings.cache_option
            location = next((label for key, label, *_ in CACHE_OPTIONS if key == option), "Unknown")
            layout.label(text=f"Pending edits · Active: {location}", icon="INFO")
        if node.cache_option != "IN_RAM":
            layout.operator("microscopynodes.apply_import", icon="CHECKMARK").reload = False


CLASSES = [MIN_OT_Refresh_Import, MIN_OT_Apply_Import]
