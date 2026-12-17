import bpy
from bpy_extras.anim_utils import animdata_get_channelbag_for_assigned_slot


REQUESTED_FRAME = "Requested Frame"
REQUESTED_PATH = f'["{REQUESTED_FRAME}"]'


def action_fcurves(action):
    return getattr(action, "fcurves", ())


def timesequence_action(holder_obj):
    animation = holder_obj.animation_data_create()
    if not animation.action:
        animation.action = bpy.data.actions.new(f"Time Sequence {holder_obj.name}")
    return animation.action


def set_keyframes_in_action(action_name, obj, data_path, keyframes, group_name="Default"):
    # Get or create the Action
    action = bpy.data.actions.get(action_name)
    if action is None:
        action = bpy.data.actions.new(action_name)

    obj.animation_data_create()
    obj.animation_data.action = action 

    # Now it's safe to create or reuse the F-Curve
    fcurve = action.fcurve_ensure_for_datablock(
        obj,
        data_path=data_path,
        group_name=group_name
    )

    # Replace existing keyframes
    fcurve.keyframe_points.clear()
    for frame, value in keyframes:
        fcurve.keyframe_points.insert(frame=frame, value=value)

    for kp in fcurve.keyframe_points:
        kp.interpolation = 'LINEAR'

    return fcurve

def get_keyframes(obj, target_data_path):
    anim_data = getattr(obj, "animation_data", None)
    if not anim_data:
        return []

    all_actions = []
    if anim_data.action:
        all_actions.append(anim_data.action)
    if anim_data.nla_tracks:
        for track in anim_data.nla_tracks:
            for strip in track.strips:
                if strip.action:
                    all_actions.append(strip.action)

    keyframes = []
    for action in all_actions:
        for fcurve in action_fcurves(action):
            # Match the target data path exactly or inside a nested property
            if fcurve.data_path == target_data_path or target_data_path in fcurve.data_path:
                keyframes.extend((kp.co.x, kp.co.y) for kp in fcurve.keyframe_points)

    return keyframes

def clear_keyframes(obj, data_path):
    anim_data = getattr(obj, "animation_data", None)
    if not anim_data or not anim_data.action:
        return

    action = anim_data.action
    fcurves = [fc for fc in action_fcurves(action) if fc.data_path == data_path]

    for fc in fcurves:
        action.fcurves.remove(fc)


def dataset_frame_bounds(dataset_model):
    frame_starts = [ch.data.frame_start or 0 for ch in dataset_model.channels]
    frame_ends = [ch.data.frame_end or 0 for ch in dataset_model.channels]
    return min(frame_starts, default=0), max(frame_ends, default=0)


def holder_frame_socket(holder_obj):
    modifier = next(
        mod
        for mod in holder_obj.modifiers
        if mod.type == "NODES" and mod.node_group is not None
        and frame_socket_identifier(mod.node_group) is not None
    )
    socket_identifier = frame_socket_identifier(modifier.node_group)
    return modifier, getattr(modifier.properties.inputs, socket_identifier)


def holder_frame_data_path(holder_obj):
    modifier, _ = holder_frame_socket(holder_obj)
    socket_identifier = frame_socket_identifier(modifier.node_group)
    return f"{modifier.path_from_id()}.properties.inputs.{socket_identifier}.value"


def ensure_dataset_frame_animation(holder_obj, dataset_model):
    """Keep the holder action editable, but defer the RAM grid's Frame until commit."""
    bounds = dataset_frame_bounds(dataset_model)
    length = max(0, bounds[1] - bounds[0])
    changed = tuple(holder_obj.get("_MiN_frame_range", ())) != bounds
    socket_path = holder_frame_data_path(holder_obj)
    if changed or (length and REQUESTED_FRAME not in holder_obj):
        _, socket = holder_frame_socket(holder_obj)
        bag = animdata_get_channelbag_for_assigned_slot(holder_obj.animation_data)
        # Migrate older file-backed holders once, keeping their edited keys.
        old_path = REQUESTED_PATH if REQUESTED_FRAME in holder_obj else socket_path
        curve = bag.fcurves.find(old_path) if bag else None
        if changed and curve:
            bag.fcurves.remove(curve)
        if length:
            holder_obj[REQUESTED_FRAME] = socket.value
            holder_obj.id_properties_ui(REQUESTED_FRAME).update(
                min=0, max=length, description="Time point offset to read from the dataset")
            if changed:
                action = timesequence_action(holder_obj)
                curve = action.fcurve_ensure_for_datablock(holder_obj, data_path=REQUESTED_PATH)
                for frame, value in zip(bounds, (0, length)):
                    curve.keyframe_points.insert(frame, value).interpolation = "LINEAR"
            elif curve:
                curve.data_path = REQUESTED_PATH
            if curve:
                curve.update_autoflags(holder_obj)
                holder_obj.animation_data.action.update_tag()
        else:
            if REQUESTED_FRAME in holder_obj:
                del holder_obj[REQUESTED_FRAME]
            socket.value = 0
        holder_obj["_MiN_frame_range"] = bounds

    # File grids follow the request immediately. RAM commits Frame with the volume data.
    animation = holder_obj.animation_data
    driver = animation and animation.drivers.find(socket_path)
    if length and dataset_model.cache_option != "IN_RAM":
        if not driver:
            driver = holder_obj.driver_add(socket_path).driver
            driver.type = "SUM"
            target = driver.variables.new().targets[0]
            target.id = holder_obj
            target.data_path = REQUESTED_PATH
    elif driver:
        holder_obj.driver_remove(socket_path)


def frame_socket_identifier(node_group):
    for item in node_group.interface.items_tree:
        if (
            getattr(item, "item_type", None) == 'SOCKET'
            and getattr(item, "in_out", None) == 'INPUT'
            and item.name == "Frame"
        ):
            return item.identifier
    return None


def drive_modifier_frame_from_holder(modifier, holder_obj, socket_identifier):
    data_path = f"properties.inputs.{socket_identifier}.value"
    try:
        modifier.driver_remove(data_path)
    except (TypeError, RuntimeError):
        pass

    fcurve = modifier.driver_add(data_path)
    driver = fcurve.driver
    driver.type = "SCRIPTED"
    driver.expression = "frame"
    while driver.variables:
        driver.variables.remove(driver.variables[0])

    var = driver.variables.new()
    var.name = "frame"
    var.targets[0].id = holder_obj
    var.targets[0].data_path = holder_frame_data_path(holder_obj)
    return fcurve


def ensure_dataset_frame_driver(holder_obj, min_obj):
    modifier = min_obj.min_gn
    node_group = min_obj.node_group
    if modifier is None or node_group is None:
        return None

    socket_identifier = frame_socket_identifier(node_group)
    if socket_identifier is None:
        return None

    return drive_modifier_frame_from_holder(modifier, holder_obj, socket_identifier)
