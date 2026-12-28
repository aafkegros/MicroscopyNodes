import platform
from typing import Literal

import bpy

from ..data_model import SceneModel


ImportScale = Literal[
    "AUTO_SCALE", "NANOMETER_SCALE", "NANOMETER_DECIMETER_SCALE",
    "NANOMETER_CENTIMETER_SCALE", "MICROMETER_SCALE",
    "MICROMETER_DECIMETER_SCALE", "MICROMETER_CENTIMETER_SCALE",
    "MILLIMETER_SCALE", "MILLIMETER_DECIMETER_SCALE",
    "MILLIMETER_CENTIMETER_SCALE", "METER_SCALE",
    "METER_DECIMETER_SCALE", "METER_CENTIMETER_SCALE",
]


class Scene:
    """Live scene-wide placement controls shared by microscopy datasets."""

    @classmethod
    def current(cls) -> "Scene":
        """Wrap the active Blender scene."""
        return cls(bpy.context.scene)

    def __init__(self, scene: bpy.types.Scene | None = None) -> None:
        self.scene = scene or bpy.context.scene

    @property
    def import_scale(self) -> ImportScale:
        """Scene-wide physical scale preset used for every dataset holder."""
        return self.scene.MiN_import_scale

    @import_scale.setter
    def import_scale(self, value: ImportScale) -> None:
        self.scene.MiN_import_scale = value

    @property
    def output_scale(self) -> float:
        """Meters represented by one Blender unit at the current import scale."""
        return SceneModel.output_scale_value(self.import_scale)

    @property
    def scene_model(self) -> SceneModel:
        """Snapshot of the scene’s output scale and import placement settings."""
        return SceneModel(
            output_scale=self.output_scale,
            import_transform=self.scene.MiN_import_loc,
        )

    def _resolve_auto_import_scale(self, dataset_model):
        from ..handle_blender_structs.units import AUTO_IMPORT_SCALE, import_scale_for_extent

        if self.scene.MiN_import_scale != AUTO_IMPORT_SCALE:
            return
        _, _, extent = dataset_model.intermediate_bbox
        input_extent_meters = float(max(extent)) * float(dataset_model.channels[0].data.unit)
        self.scene.MiN_import_scale = import_scale_for_extent(input_extent_meters)

    def _update_dataset_scale(self, dataset, dataset_model):
        self._resolve_auto_import_scale(dataset_model)
        scene_model = self.scene_model
        dataset.holder.set_scene(scene_model)


def set_background_color(channels=None):
    if channels is None:
        channels = bpy.context.scene.MiN_channelList
    bgcol = (0.2,0.2,0.2, 1)
    emitting = [ch.emission for ch in channels if (ch.surface or ch.volume) or ch.labelmask]
    if all(emitting):
        bgcol = (0, 0, 0, 1)
    if all([(not emit) for emit in emitting]):
        bgcol = (1, 1, 1, 1)
    try:
        bpy.context.scene.world.node_tree.nodes["Background"].inputs[0].default_value = bgcol
    except:
        pass
    return


def set_render_settings():
    scn = bpy.context.scene
    scn.render.engine = 'CYCLES'

    eevee = getattr(scn, "eevee", None)
    if eevee is not None:
        volumetric_tile_size = '2' if platform.system() == "Windows" else '1' # windows can be buggy with eevee and large window size

        for attr, value in {
            "volumetric_tile_size": volumetric_tile_size,
            "volumetric_end": 300,
            "taa_samples": 64,
        }.items():
            if hasattr(eevee, attr):
                setattr(eevee, attr, value)

    scn.view_settings.view_transform = 'Standard'
    scn.cycles.volume_biased = True
    scn.cycles.transparent_max_bounces = 40
    scn.cycles.use_denoising = False

    set_workspace_viewport_scene_world()
    return


def set_workspace_viewport_scene_world(workspace_name="Shading"):
    ws = bpy.data.workspaces.get(workspace_name)
    if ws is None:
        raise RuntimeError(f"No workspace named {workspace_name!r}")

    for screen in ws.screens:
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue

            for space in area.spaces:
                if space.type != "VIEW_3D":
                    continue

                space.shading.type = "RENDERED"
                space.shading.use_scene_world_render = True
                space.shading.use_scene_lights_render = True

                space.shading.use_scene_world = True
                space.shading.use_scene_lights = True

            area.tag_redraw()
