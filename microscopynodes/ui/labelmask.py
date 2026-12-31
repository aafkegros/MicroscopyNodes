"""Common controls for the dataset panel and individual label import nodes."""
from ..importing.preparation import default_mesher


def draw_meshing(layout, owner, storage, prefix=""):
    layout.prop(owner, prefix + "mesher", text="Labelmasking:")
    backend = getattr(owner, prefix + "mesher")
    if backend == "auto":
        backend = default_mesher(storage)
        layout.label(text="Dual Contouring" if backend == "openvdb" else "Marching Cubes")
    if backend == "openvdb":
        layout.prop(owner, prefix + "adaptivity", slider=True)
    else:
        layout.prop(owner, prefix + "reduction_factor")
        if getattr(owner, prefix + "reduction_factor"):
            layout.prop(owner, prefix + "max_error")


def draw_label_settings(box, scene, enabled, choices=()):
    if any(ch.labelmask for ch in scene.MiN_channelList):
        controls = box.column(align=True)
        controls.enabled = enabled
        if len(set(choices)) > 1 and not scene.MiN_label_override:
            controls.label(text="Mixed settings · edit to apply to all masks", icon="INFO")
        draw_meshing(controls, scene, scene.MiN_cache_option, "MiN_label_")


def restore_meshing(scene, choices):
    """Populate common controls from applied recipe nodes. Mixed nodes stay independent."""
    choices = set(choices)
    if len(choices) == 1:
        mesher, parameters = choices.pop()
        scene.MiN_label_mesher = mesher or "auto"
        for key, value in parameters:
            setattr(scene, "MiN_label_" + key, value)
    scene.MiN_label_override = False


def apply_meshing(scene, viz, existing):
    if not viz.labelmask or (viz.ix in existing and not scene.MiN_label_override):
        return
    viz.surf_resolution = 0
    choice = scene.MiN_label_mesher
    viz.mesher = None if choice == "auto" else choice
    if (viz.mesher or default_mesher(scene.MiN_cache_option)) == "openvdb":
        viz.adaptivity = scene.MiN_label_adaptivity
    else:
        viz.reduction_factor = scene.MiN_label_reduction_factor
        if viz.reduction_factor:
            viz.max_error = scene.MiN_label_max_error
