import bpy
from bpy_extras.anim_utils import animdata_get_channelbag_for_assigned_slot


REQUESTED_FRAME = "Requested Frame"
REQUESTED_PATH = f'["{REQUESTED_FRAME}"]'


def dataset_frame_bounds(dataset_model, holder=None):
    frame_starts = [ch.data.frame_start or 0 for ch in dataset_model.channels]
    frame_ends = [ch.data.frame_end or 0 for ch in dataset_model.channels]
    if holder is not None and "_MiN_frame_range" in holder:
        start, end = holder["_MiN_frame_range"]
        frame_starts.append(start)
        frame_ends.append(end)
    return min(frame_starts, default=0), max(frame_ends, default=0)


def holder_frame_socket(holder_obj):
    for modifier in holder_obj.modifiers:
        if modifier.type != "NODES" or not modifier.node_group:
            continue
        for item in modifier.node_group.interface.items_tree:
            if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.name == "Frame":
                return modifier, getattr(modifier.properties.inputs, item.identifier)
    raise ValueError("Holder has no Frame input")


def _reset_frame_range(holder, socket, bounds):
    # v3.1.4 keyed the modifier directly and had no saved frame range.
    bag = animdata_get_channelbag_for_assigned_slot(holder.animation_data)
    legacy = "_MiN_frame_range" not in holder
    path = socket.path_from_id("value") if legacy else REQUESTED_PATH
    curve = bag.fcurves.find(path) if bag else None
    start, end = bounds
    if curve and (not legacy or end <= start):
        bag.fcurves.remove(curve)
        curve = None

    if end <= start:
        holder.pop(REQUESTED_FRAME, None)
        socket.value = 0
        return

    holder[REQUESTED_FRAME] = 0
    holder.id_properties_ui(REQUESTED_FRAME).update(
        min=0, max=end - start, description="Time point offset to read from the dataset")
    animation = holder.animation_data_create()
    if not animation.action:
        animation.action = bpy.data.actions.new(f"Time Sequence {holder.name}")
    if curve:
        # Keep the user's edited timing when moving off the modifier socket.
        curve.data_path = REQUESTED_PATH
    else:
        curve = animation.action.fcurve_ensure_for_datablock(holder, data_path=REQUESTED_PATH)
        for frame in bounds:
            curve.keyframe_points.insert(frame, frame - start).interpolation = "LINEAR"
    curve.update_autoflags(holder)
    animation.action.update_tag()


def ensure_dataset_frame_animation(holder_obj, dataset_model, *, extend=False):
    """Keep edited timing across cache switches. Only file grids need a driver."""
    bounds = dataset_frame_bounds(dataset_model, holder_obj if extend else None)
    _, socket = holder_frame_socket(holder_obj)
    if tuple(holder_obj.get("_MiN_frame_range", ())) != bounds:
        if extend and REQUESTED_FRAME in holder_obj:
            # Only stretch the default linear ramp. Leave custom retiming intact.
            old = holder_obj["_MiN_frame_range"]
            holder_obj.id_properties_ui(REQUESTED_FRAME).update(max=bounds[1] - bounds[0])
            bag = animdata_get_channelbag_for_assigned_slot(holder_obj.animation_data)
            curve = bag.fcurves.find(REQUESTED_PATH) if bag else None
            if curve and len(curve.keyframe_points) == 2 and all(
                    k.interpolation == "LINEAR" and tuple(k.co) == (t, t - old[0])
                    for k, t in zip(curve.keyframe_points, old)):
                for key, t in zip(curve.keyframe_points, bounds):
                    key.co = (t, t - bounds[0])
                curve.update()
        else:
            _reset_frame_range(holder_obj, socket, bounds)
        holder_obj["_MiN_frame_range"] = bounds

    path = socket.path_from_id("value")
    animation = holder_obj.animation_data
    existing = animation and animation.drivers.find(path)
    if dataset_model.cache_option == "IN_RAM" or bounds[0] == bounds[1]:
        if existing:
            holder_obj.driver_remove(path)
    elif not existing:
        driver = holder_obj.driver_add(path).driver
        driver.type = "SUM"
        target = driver.variables.new().targets[0]
        target.id = holder_obj
        target.data_path = REQUESTED_PATH
