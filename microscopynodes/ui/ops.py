import time

import bpy
from bpy.types import Operator
from ..data_model import DatasetModel
from ..file_to_array.gui_adapter import load_error_message
from ..io.local_file_process import LocalFileProcess
from ..io.generate import generate_local_files
from ..blender_state import Scene, Dataset
from .gui_to_data_model import parse_blender_ui
from ..handle_blender_structs.progress_handling import clear_progress
from ..data_model import channel_name_error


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
        if min_obj is None:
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


def apply_import(context, model, previous, *, holder, update_data, update_settings, pending_stream=None):
    if not update_data and not update_settings:
        return {'FINISHED'}
    scene = Scene.from_blender_ui(context) if update_settings else Scene(context.scene)
    dataset = Dataset(holder=holder, scene=scene)
    if holder is not None and dataset.holder is None:
        raise ValueError("The reload holder is no longer available")
    clear_progress()
    dataset.set_state(model, update_data, update_settings, pending_stream=pending_stream)
    select_post_load_object(context, dataset, previous)
    if update_settings:
        context.scene.MiN_overwrite_render_settings = False
    return {'FINISHED'}


def import_options(scene):
    return dict(holder=scene.MiN_reload, update_data=scene.MiN_update_data,
                update_settings=scene.MiN_update_settings)


class TifLoadOperator(bpy.types.Operator):
    """ Load a microscopy dataset using the selected storage mode"""
    bl_idname ="microscopynodes.load"
    bl_label = "Load"

    _timer = None
    pending_stream = None
    local_file_process = None
    dataset_model: DatasetModel = None

    @classmethod
    def poll(cls, context):
        if context.window_manager.MiN_load_running:
            return False
        error = channel_list_error(context)
        if error is not None:
            cls.poll_message_set(error)
            return False
        return True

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
        if self.pending_stream is not None:
            self.pending_stream.cancel_load()
            self.pending_stream = None
        if self.local_file_process is not None:
            self.local_file_process.close()
            self.local_file_process = None
        context.window_manager.MiN_load_running = False
        context.window_manager.MiN_cancel_load_requested = False
        clear_progress()

    def _failed(self, context, error):
        self._cleanup(context)
        report_load_error(self, context, error)
        return {'CANCELLED'}

    def _read_progress(self, context):
        progress = self.local_file_process.progress()
        if progress is not None:
            context.scene.MiN_progress_str = progress

    def _finish(self, context):
        self.dataset_model = self.local_file_process.result()
        self._cleanup(context)
        return apply_import(context, self.dataset_model, self.prev_active_obj, **self.import_settings)

    def modal(self, context, event):
        if context.window_manager.MiN_cancel_load_requested:
            self._cleanup(context)
            return {'CANCELLED'}
        if event.type == 'TIMER':
            if context.area is not None:
                for region in context.area.regions:
                    region.tag_redraw()
            try:
                if self.pending_stream is not None:
                    if context.scene != self.pending_stream.scene:
                        self._cleanup(context)
                        return {'CANCELLED'}
                    if bpy.app.is_job_running("RENDER"):
                        return {'RUNNING_MODAL'}
                    if time.monotonic() >= self.load_deadline:
                        raise TimeoutError("Timed out loading the initial volume data")
                    if not self.pending_stream.refresh():
                        return {'RUNNING_MODAL'}
                    result = apply_import(context, self.dataset_model, self.prev_active_obj,
                                          pending_stream=self.pending_stream, **self.import_settings)
                    self.pending_stream = None
                    self._cleanup(context)
                    return result
                self._read_progress(context)
                returncode = self.local_file_process.poll()
                if returncode is None:
                    return {"RUNNING_MODAL"}
                if returncode != 0:
                    raise RuntimeError(self.local_file_process.error())
                return self._finish(context)
            except Exception as error:
                return self._failed(context, error)
        if event.type in {'RIGHTMOUSE', 'ESC'}:  # Cancel
            self._cleanup(context)
            return {'CANCELLED'}

        return {"PASS_THROUGH"}


    def execute(self, context):
        wm = context.window_manager
        clear_progress()
        try:
            self.dataset_model = parse_blender_ui()
            # A modal export can finish after the panel selection changed.
            self.import_settings = import_options(context.scene)
            self.prev_active_obj = context.active_object
            ram = self.dataset_model.cache_option == "IN_RAM"
            if (not self.import_settings["update_data"] or (ram and bpy.app.background)
                    or (not ram and generate_local_files(self.dataset_model, cached_only=True) is not None)):
                return apply_import(context, self.dataset_model, self.prev_active_obj, **self.import_settings)
            if ram:
                from ..blender_state.in_memory import StreamingDataset
                self.pending_stream = StreamingDataset(context, self.dataset_model)
                self.load_deadline = time.monotonic() + 120
                self.pending_stream.begin_load(self.import_settings["holder"], self.dataset_model)
                clear_progress()
            else:
                self.local_file_process = LocalFileProcess(
                    self.dataset_model,
                    blender_binary=bpy.app.binary_path,
                    package_name=__package__.rsplit(".ui", 1)[0],
                )
        except Exception as error:
            return self._failed(context, error)
        context.window_manager.MiN_cancel_load_requested = False
        context.window_manager.MiN_load_running = True
        self._timer = wm.event_timer_add(0.02 if ram else 0.1, window=context.window)
        wm.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        self._cleanup(context)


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
            dataset_model = parse_blender_ui()
            return apply_import(context, dataset_model, context.active_object,
                                **import_options(context.scene))
        except (ValueError, RuntimeError) as error:
            report_load_error(self, context, error)
            return {'CANCELLED'}


class RestartReaderOperator(Operator):
    """Restart the shared RAM reader and resume the current view without reloading datasets"""
    bl_idname = "microscopynodes.restart_reader"
    bl_label = "Restart RAM Reader"

    @classmethod
    def poll(cls, context):
        from ..blender_state import streams
        return streams.can_restart_reader(context)

    def execute(self, context):
        from ..blender_state import streams
        try:
            streams.restart_reader()
            if context.scene.MiN_progress_str.startswith("Load failed:"):
                clear_progress()
        except OSError as error:
            report_load_error(self, context, error)
            return {"CANCELLED"}
        return {"FINISHED"}


class ArrayOptionSelectOperator(bpy.types.Operator):
    """Select dataset resolution"""
    bl_idname = "microscopynodes.arrayselection"
    bl_label = "Load array option"
    ix: bpy.props.IntProperty()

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
    filepath: bpy.props.StringProperty(
        name="filepath",
        description="Microscopy image or BigDataViewer XML path",
        default = ""
        )
    directory: bpy.props.StringProperty(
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
