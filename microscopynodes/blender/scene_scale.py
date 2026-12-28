"""Apply scene scale changes to Blender dataset holders."""
from ..models.units import AUTO_IMPORT_SCALE, import_scale_for_extent, import_scale_items


def _holder_extent_units(holder):
    from mathutils import Vector

    corners = []
    for child in holder.children:
        child_corners = getattr(child, "bound_box", None)
        if not child_corners:
            continue
        for corner in child_corners:
            corners.append(child.matrix_local @ Vector(corner))

    if not corners:
        return 0.0

    return max(
        max(corner[axis] for corner in corners) - min(corner[axis] for corner in corners)
        for axis in range(3)
    )


def auto_import_scale_for_scene(scene):
    input_extents = []
    for obj in scene.objects:
        if "_MiN_dataset_input_scale" not in obj:
            continue
        extent_units = _holder_extent_units(obj)
        if extent_units > 0:
            input_extents.append(extent_units * float(obj["_MiN_dataset_input_scale"]))

    if not input_extents:
        return None

    return import_scale_for_extent(max(input_extents))


def update_import_scale(self, context):
    # This is essentially a placeholder for a more developed Scene Object that actually knows of its data
    from ..objects.factories import MinObjectFactory
    from ..models import SceneModel
    from .constants import min_keys

    if self.MiN_import_scale == AUTO_IMPORT_SCALE:
        import_scale = auto_import_scale_for_scene(context.scene)
        if import_scale is not None:
            self.MiN_import_scale = import_scale
        return

    scene_model = SceneModel(
        output_scale=self.MiN_import_scale,
        import_transform=self.MiN_import_loc,
    )
    for obj in context.scene.objects:
        if "_MiN_dataset_input_scale" not in obj:
            continue
        MinObjectFactory(min_keys.HOLDER, obj=obj).set_scene(scene_model)


def import_scale_property(update=update_import_scale):
    from bpy.props import EnumProperty

    return EnumProperty(
        name="Microscopy scale -> Blender scale",
        items=import_scale_items(),
        description="Defines the scale transform from physical dataset units to Blender meters.",
        default=AUTO_IMPORT_SCALE,
        update=update,
    )


def register_import_scale_property(scene_type):
    scene_type.MiN_import_scale = import_scale_property()
