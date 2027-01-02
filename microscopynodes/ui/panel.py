import textwrap

import bpy
from ..importing.reload import valid_reload_object
from ..io.readers.zarr import OFFLINE_ERROR
from .array_options import selected_array_option
from .file_selection import EXPERIMENTAL_NOTICE, ISSUE_URL
from .settings import MIXED_SETTINGS, get_cache_dir, reload_selection
from .preferences import addon_preferences
from .labelmask import draw_label_settings

def wrapped(text, width, ui_scale):
    """Lines of text that fit labels in a region of this width in pixels. Approximate: characters differ in width."""
    columns = max(int((width - 30) / (7.5 * (ui_scale or 1.0))), 20)
    return [part for line in text.splitlines() for part in textwrap.wrap(line, columns)]


def draw_online_access(layout, context):
    """Offer Blender's own preference only for a blocked network request."""
    scene = context.scene
    if OFFLINE_ERROR not in scene.MiN_progress_str:
        return
    if not bpy.app.online_access:
        if bpy.app.online_access_override:
            layout.label(text="Restart Blender without --offline-mode", icon="INFO")
        else:
            layout.prop(context.preferences.system, "use_online_access", text="Allow Online Access", toggle=True)
    elif not scene.MiN_enable_ui and scene.MiN_input_file:
        # A failed metadata read leaves Load disabled. Reapply the same URL
        # without opening the file browser or starting the dataset import.
        row = layout.row()
        row.operator_context = "EXEC_DEFAULT"
        row.operator("microscopynodes.select_path", text="Retry Metadata", icon="FILE_REFRESH").filepath = scene.MiN_input_file


class TIFLoadPanel(bpy.types.Panel):
    bl_idname = "SCENE_PT_zstackpanel"
    bl_label = "Microscopy Nodes"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "scene"

    def draw(self, context):
        layout = self.layout
        scn = context.scene
        wm = context.window_manager
        try:
            reload_object = scn.MiN_reload
        except ReferenceError:
            reload_object = None
        reload_object_is_valid = valid_reload_object(reload_object, scene=scn)
        mixed = False
        masks = {}
        if reload_object_is_valid:
            try:
                path, settings = reload_selection(reload_object, masks=masks)
            except ValueError as exc:
                layout.prop(scn, "MiN_reload", icon="OUTLINER_OB_MESH")
                for line in wrapped(str(exc), context.region.width, context.preferences.system.ui_scale):
                    layout.label(text=line, icon="INFO")
                if wm.MiN_load_running:
                    layout.operator("microscopynodes.cancel_load", text="Cancel", icon="CANCEL")
                else:
                    layout.operator("microscopynodes.restart_reader", icon="FILE_REFRESH")
                    draw_online_access(layout, context)
                return
            mixed = bool(path and settings is None)
            if mixed:
                for line in wrapped(MIXED_SETTINGS, context.region.width, context.preferences.system.ui_scale):
                    layout.label(text=line, icon="INFO")
        data_inputs_enabled = not reload_object_is_valid or (scn.MiN_update_data and not mixed)
        settings_inputs_enabled = not reload_object_is_valid or scn.MiN_update_settings

        source_col = layout.column(align=True)
        source_col.label(text="TIFF, OME-Zarr (experimental: MRC, BDV-H5, IMS, ND2)")
        row = source_col.row(align=True)
        row.prop(bpy.context.scene, 'MiN_input_file', text= '')
        row.operator("microscopynodes.select_path", text="", icon='FILEBROWSER')

        prefs = addon_preferences(context)
        option = selected_array_option()
        storage = scn.MiN_cache_option if scn.MiN_enable_ui and option is not None and not mixed else None
        if option is not None and not mixed:
            row = source_col.row(align=True)
            row.prop(scn, "MiN_selected_array_option", text="")
            if storage:
                row.prop(scn, "MiN_cache_option", text="")

        source_col.enabled = data_inputs_enabled
        
        
        # # Create two columns, by using a split layout.
        split = layout.split()

        # First column
        col1 = split.column(align=True)
        col1.alignment='RIGHT'
        col2 = split.column(align=True)

        size_fields = [("xy", "MiN_ui_xy_size")]
        if addon_preferences(context).always_show_xyz_pixel_sizes or scn.MiN_x_size != scn.MiN_y_size:
            size_fields = [("x", "MiN_x_size"), ("y", "MiN_y_size")]
        size_fields.append(("z", "MiN_z_size"))

        for axis, prop in size_fields:
            col1.label(text=f"{axis} pixel size:")
            row = col2.row(align=True)
            row.prop(scn, prop, emboss=True)
            row.prop(scn, "MiN_unit", emboss=False)

        col1.label(text="axes:")
        col2.prop(scn, "MiN_axes_order", emboss=True)

        if 't' in scn.MiN_axes_order:
            col1.label(text='time:')
            rowt = col2.row(align=True)
            rowt.prop(scn,'MiN_load_start_frame')
            rowt.prop(scn,'MiN_load_end_frame')

        col1.enabled = bool(scn.MiN_input_file) and data_inputs_enabled
        col2.enabled = bool(scn.MiN_input_file) and data_inputs_enabled

        
        col = layout.column(align=False)  

        col.template_list("SCENE_UL_Channels", "", bpy.context.scene, "MiN_channelList", bpy.context.scene, "MiN_ch_index", rows=max(len(bpy.context.scene.MiN_channelList),1),sort_lock=True)

        col.enabled = scn.MiN_enable_ui and (
            data_inputs_enabled or settings_inputs_enabled
        )

        row = layout.row(align=True)
        row.label(text="", icon='FILE_REFRESH')
        row.prop(bpy.context.scene, 'MiN_reload', icon="OUTLINER_OB_MESH")
        if reload_object_is_valid:
            if storage and storage != "IN_RAM":
                mask = row.row(align=True)
                mask.enabled = data_inputs_enabled
                mask.prop(scn, 'MiN_load_with_mask', icon="HIDE_OFF")
            row.prop(bpy.context.scene, 'MiN_update_data', icon="FILE")
            row.prop(bpy.context.scene, 'MiN_update_settings', icon="MATERIAL_DATA")
        row.enabled = scn.MiN_enable_ui or reload_object_is_valid

        
        
        # layout.separator()
        layout.separator()
        # col = layout.column(align=False)  
        # row = col.row(align=False)
        action = layout.column(align=False)
        if wm.MiN_load_running:
            action.operator("microscopynodes.cancel_load", text="Cancel", icon="CANCEL")
        elif not reload_object_is_valid:
            action.operator("microscopynodes.load", text="Load")
        else:
            action.operator("microscopynodes.load", text="Reload")
        action.enabled = wm.MiN_load_running or (scn.MiN_enable_ui and not (mixed and scn.MiN_update_data))

        from ..streaming import handlers
        can_restart = handlers.can_restart_reader(context)
        show_restart = storage == "IN_RAM" and can_restart
        stopped = not wm.MiN_load_running and handlers.reader_stopped()
        message = scn.MiN_progress_str
        experimental_error = message.endswith(EXPERIMENTAL_NOTICE)
        failed = experimental_error or message.startswith(("Load failed:", "RAM error:")) or not scn.MiN_enable_ui
        if message and failed and not wm.MiN_load_running:
            # Loading failed. Show the message in full, a disabled field would truncate it.
            error = layout.column(align=True)
            error.alert = True
            if experimental_error:
                message = message.removesuffix(ISSUE_URL).rstrip()
            for ix, line in enumerate(wrapped(message, context.region.width, context.preferences.system.ui_scale)):
                error.label(text=line, icon="ERROR" if ix == 0 else "BLANK1")
            draw_online_access(layout, context)
            actions = layout.row(align=True)
            actions.operator("microscopynodes.copy_load_message", text="Copy Error", icon="COPYDOWN")
            if experimental_error:
                actions.operator("wm.url_open", text="Open GitHub Issue", icon="URL").url = ISSUE_URL
        elif wm.MiN_load_running or "\n" in message:
            for line in wrapped(message or "Loading…", context.region.width, context.preferences.system.ui_scale):
                action.label(text=line)
            if not wm.MiN_load_running:
                action.operator("microscopynodes.copy_load_message", text="Copy Log", icon="COPYDOWN")
        elif message or not scn.MiN_ram_status:
            status = action.row(align=True)
            status.prop(scn, 'MiN_progress_str', emboss=False)
            if message and not wm.MiN_load_running:
                status.operator("microscopynodes.copy_load_message", text="", icon="COPYDOWN")

        if stopped:
            action.label(text="RAM reader stopped · Restart next to slice culling", icon="ERROR")
        elif not wm.MiN_load_running and scn.MiN_ram_status:
            for line in scn.MiN_ram_status.splitlines():
                icon = "CHECKMARK" if line.startswith("Final · ") else "NONE"
                for part in wrapped(line, context.region.width, context.preferences.system.ui_scale):
                    action.label(text=part, icon=icon)
                    icon = "NONE"

        box = layout.box()
        on_load_split = box.split(factor=0.17, align=True)
        title_column = on_load_split.column(align=True)
        title_column.alignment = 'CENTER'
        title_column.label(text="On load")
        settings_split = on_load_split.split(factor=0.5, align=True)
        scene_controls = settings_split.row(align=True)
        scene_controls.alignment = 'RIGHT'
        scene_controls.label(text="Scene", icon="SCENE_DATA")
        scene_controls.prop(
            scn,
            'MiN_overwrite_background_color',
            text='',
            icon="WORLD",
            icon_only=True,
            emboss=True,
        )
        scene_controls.prop(
            scn,
            'MiN_overwrite_render_settings',
            text='',
            icon="SCENE",
            icon_only=True,
            emboss=True,
        )
        slice_controls = settings_split.row(align=True)
        slice_controls.alignment = 'RIGHT'
        slice_controls.label(text="Slicing", icon="SURFACE_NCURVE")
        slice_controls.prop_enum(
            addon_preferences(context),
            "slice_cube_mode",
            "GEOMETRY",
            text="",
            icon="GEOMETRY_NODES",
        )
        slice_controls.prop_enum(
            addon_preferences(context),
            "slice_cube_mode",
            "SHADER",
            text="",
            icon="MATERIAL",
        )
        on_load_split.enabled = settings_inputs_enabled

        draw_label_settings(box, scn, data_inputs_enabled, masks.values())

        if storage:
            row = layout.split(factor=0.17, align=True)
            row.label(text="Cache:")
            if storage == "IN_RAM":
                ram = row.column(align=True)
                settings = ram.row(align=True)
                controls = settings.row(align=True)
                controls.enabled = data_inputs_enabled
                controls.prop(prefs, "ram_limit_mib")
                controls.prop(prefs, "ram_slice_cube", text="", icon="SURFACE_NCURVE", toggle=True)
                if show_restart:
                    restart = settings.row(align=True)
                    restart.alert = stopped
                    restart.operator("microscopynodes.restart_reader", text="", icon="FILE_REFRESH")
                ram.column(align=True).prop(prefs, "ram_loading", expand=True)
            elif storage == "PATH":
                row.prop(scn, "MiN_cache_path", text="")
            elif storage == "WITH_PROJECT" and not bpy.data.is_saved:
                row.label(text="Save the .blend file first", icon='ERROR')
            else:
                row.label(text=get_cache_dir())
            row.enabled = data_inputs_enabled or show_restart

        if can_restart and not show_restart:
            layout.operator("microscopynodes.restart_reader", icon="FILE_REFRESH")

        row = layout.row(align=True)
        row.label(text="", icon='CON_SIZELIKE')
        row.prop(bpy.context.scene, 'MiN_import_scale', emboss=True,text="")
        row.label(text="", icon='ORIENTATION_PARENT')
        row.prop(bpy.context.scene, 'MiN_import_loc', emboss=True,text="")
        row.enabled = settings_inputs_enabled

       
CLASSES = [TIFLoadPanel]
