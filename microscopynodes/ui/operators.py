"""Blender operators for dataset imports, file selection and RAM reader restart."""
import time

import bpy
from bpy.types import Operator
from ..importing.preparation import ImportBatch
from ..models.names import channel_name_error
from .file_selection import load_error_message
from ..importing.pipeline import apply_import, build_request, prepare_data, run_import
from .settings import parse_blender_ui
from ..importing.progress import clear_progress


def report_load_error(operator, context, error):
    model = getattr(operator, "dataset_model", None)
    path = model.channels[0].data.source if model and model.channels else getattr(context.scene, "MiN_input_file", "")
    message = load_error_message(path, error)
    context.scene.MiN_progress_str = f"Load failed: {message}"
    operator.report({'ERROR'}, message)


class CopyLoadMessageOperator(Operator):
    """Copy the full load message to the clipboard"""
    bl_idname = "microscopynodes.copy_load_message"
    bl_label = "Copy Load Message"

    def execute(self, context):
        context.window_manager.clipboard = context.scene.MiN_progress_str
        return {'FINISHED'}


def channel_list_error(context):
    for channel in context.scene.MiN_channelList:
        error = channel_name_error(channel.name)
        if error is not None:
            return f"{error} ({channel.name!r})"
    return None


def select_post_load_object(context, dataset, previous_active_obj):
    try:
        if previous_active_obj is not None and previous_active_obj.name in bpy.data.objects:
            previous_active_obj.select_set(True)
            context.view_layer.objects.active = previous_active_obj
            return
    except Exception:
        pass

    for min_obj in (dataset.volume, dataset.surface, dataset.labelmask, dataset.axes, dataset.slicecube):
        if min_obj is None or not min_obj.exists:
            continue
        obj = min_obj.object
        if obj is None:
            continue
        try:
            obj.select_set(True)
            context.view_layer.objects.active = obj
            return
        except Exception:
            continue


def gui_request(context):
    scene = context.scene
    if scene.MiN_reload is not None and not (scene.MiN_update_data or scene.MiN_update_settings):
        return None
    model = parse_blender_ui()
    return build_request(
        model, context=context, holder=scene.MiN_reload,
        update_data=scene.MiN_update_data, update_settings=scene.MiN_update_settings,
        overwrite_background_color=scene.MiN_overwrite_background_color,
        overwrite_render_settings=scene.MiN_overwrite_render_settings,
    )


def finish_gui_import(context, request, dataset, previous):
    if request.update_data:
        request.scene.MiN_reload = dataset.holder.object
    select_post_load_object(context, dataset, previous)
    if request.update_settings and request.overwrite_render_settings:
        request.scene.MiN_overwrite_render_settings = False
    return {'FINISHED'}


class ImportOperator:
    """Shared modal preparation, progress reporting and cancellation for import jobs."""

    _timer = None
    job = None
    dataset_model: ImportBatch | None = None

    def _remove_timer(self, context):
        if self._timer is None:
            return
        try:
            context.window_manager.event_timer_remove(self._timer)
        except Exception:
            pass
        self._timer = None

    def _cleanup(self, context):
        self._remove_timer(context)
        if self.job is not None:
            self.job.close()
            self.job = None
        context.window_manager.MiN_load_running = False
        context.window_manager.MiN_cancel_load_requested = False
        clear_progress()

    def _failed(self, context, error):
        self._cleanup(context)
        report_load_error(self, context, error)
        return {'CANCELLED'}

    def _show_progress(self, context):
        if self.job.stream is not None:
            progress = self.job.stream.loading_status() or "Preparing RAM data…"
        elif self.job.worker is not None:
            progress = self.job.worker.progress()
        else:
            return
        if progress is not None and context.scene.MiN_progress_str != progress:
            context.scene.MiN_progress_str = progress

    def modal(self, context, event):
        if (context.window_manager.MiN_cancel_load_requested or event.type in {'RIGHTMOUSE', 'ESC'}
                or context.scene != self.job.request.scene):
            self._cleanup(context)
            return {'CANCELLED'}
        if event.type != 'TIMER':
            return {'PASS_THROUGH'}
        if context.area is not None:
            for region in context.area.regions:
                region.tag_redraw()
        try:
            if bpy.app.is_job_running("RENDER"):
                return {'RUNNING_MODAL'}
            if self.job.poll(context):
                return self._finish(context)
            self._show_progress(context)
            if self.job.stream is not None and self.job.stream.reader.timed_out(self.load_deadline):
                raise TimeoutError("Timed out loading the initial volume data")
            return {'RUNNING_MODAL'}
        except Exception as error:
            return self._failed(context, error)

    def execute(self, context):
        wm = context.window_manager
        clear_progress()
        try:
            request = self._request(context)
            if request is None:
                return {'FINISHED'}
            self.dataset_model = request.model
            self.prev_active_obj = context.active_object
            self.job = prepare_data(request, context=context, modal=not bpy.app.background)
            if self.job.ready:
                return self._finish(context)
            self._show_progress(context)
            ram = self.job.stream is not None
            self.load_deadline = time.monotonic() + 120
            wm.MiN_cancel_load_requested = False
            wm.MiN_load_running = True
            self._timer = wm.event_timer_add(0.02 if ram else 0.1, window=context.window)
            wm.modal_handler_add(self)
            return {'RUNNING_MODAL'}
        except Exception as error:
            return self._failed(context, error)

    def cancel(self, context):
        self._cleanup(context)


class TifLoadOperator(ImportOperator, bpy.types.Operator):
    """ Load a microscopy dataset using the selected storage mode"""
    bl_idname ="microscopynodes.load"
    bl_label = "Load"

    @classmethod
    def poll(cls, context):
        if context.window_manager.MiN_load_running:
            return False
        error = channel_list_error(context)
        if error is not None:
            cls.poll_message_set(error)
            return False
        return True

    def _request(self, context):
        return gui_request(context)

    def _finish(self, context):
        request = self.job.request
        dataset = apply_import(self.job, context=context)
        self._cleanup(context)
        return finish_gui_import(context, request, dataset, self.prev_active_obj)


class TifLoadCancelOperator(bpy.types.Operator):
    """Cancel the current load [Esc]"""

    bl_idname = "microscopynodes.cancel_load"
    bl_label = "Cancel"

    @classmethod
    def poll(cls, context):
        return context.window_manager.MiN_load_running

    def execute(self, context):
        context.window_manager.MiN_cancel_load_requested = True
        return {'FINISHED'}


class TifLoadBackgroundOperator(bpy.types.Operator):
    """ Load a microscopy image. Resaves your data into vdb (volume) and abc (mask) formats into Cache Folder"""
    bl_idname ="microscopynodes.load_background"
    bl_label = "Load"

    @classmethod
    def poll(cls, context):
        error = channel_list_error(context)
        if error is not None:
            cls.poll_message_set(error)
            return False
        return True

    def execute(self, context):
        try:
            request = gui_request(context)
            if request is None:
                return {'FINISHED'}
            self.dataset_model = request.model
            previous = context.active_object
            dataset = run_import(request, context=context)
            clear_progress()
            return finish_gui_import(context, request, dataset, previous)
        except Exception as error:
            report_load_error(self, context, error)
            return {'CANCELLED'}


class RestartReaderOperator(Operator):
    """Restart the shared reader and resume saved RAM imports in this scene using their applied settings"""
    bl_idname = "microscopynodes.restart_reader"
    bl_label = "Restart RAM Reader"

    @classmethod
    def poll(cls, context):
        from ..streaming import handlers
        return handlers.can_restart_reader(context)

    def execute(self, context):
        from ..streaming import handlers
        try:
            errors = handlers.restart_reader(context)
            if errors:
                context.scene.MiN_progress_str = f"RAM error: {errors}"
                self.report({"WARNING"}, errors)
            elif context.scene.MiN_progress_str.startswith(("Load failed:", "RAM error:")):
                clear_progress()
        except OSError as error:
            report_load_error(self, context, error)
            return {"CANCELLED"}
        return {"FINISHED"}


class ArrayOptionSelectOperator(bpy.types.Operator):
    """Select dataset resolution"""
    bl_idname = "microscopynodes.arrayselection"
    bl_label = "Load array option"
    ix: bpy.props.IntProperty()  # type: ignore[valid-type]

    def execute(self, context):
        context.scene.MiN_selected_array_option = str(self.ix)
        return {'FINISHED'}

class ArrayOptionMenu(bpy.types.Menu):
    bl_label = "Dataset resolutions"
    bl_idname = "SCENE_MT_ArrayOptionMenu"

    def draw(self, context):
        layout = self.layout
        for ix, array_option in enumerate(bpy.context.scene.MiN_array_options):
            prop = layout.operator(ArrayOptionSelectOperator.bl_idname, text=array_option.ui_text, icon=array_option.icon)
            prop.ix = ix

class SelectPathOperator(Operator):
    """Select file or directory"""
    bl_idname = "microscopynodes.select_path"
    bl_label = "Select path"
    bl_options = {'REGISTER'}

    # These are magic keywords for Blender 
    filepath: bpy.props.StringProperty(  # type: ignore[valid-type]
        name="filepath",
        description="Microscopy image or BigDataViewer XML path",
        default = ""
        )
    directory: bpy.props.StringProperty(  # type: ignore[valid-type]
        name="directory",
        description=".zarr path",
        default= ""
        )
    
    def execute(self, context):
        if self.filepath != "":
            bpy.context.scene.MiN_input_file = self.filepath
        elif self.directory != "":
            bpy.context.scene.MiN_input_file = self.directory
        return {'FINISHED'}

    def invoke(self, context, event):
        self.filepath = ""
        self.directory = ""
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}


CLASSES = [CopyLoadMessageOperator, RestartReaderOperator, TifLoadOperator, TifLoadCancelOperator, TifLoadBackgroundOperator, ArrayOptionSelectOperator, ArrayOptionMenu, SelectPathOperator]
