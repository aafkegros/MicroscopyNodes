import bpy
from nodebpy import TreeBuilder, geometry as g, shader as s
import numpy as np

from ..handle_blender_structs.min_keys import min_keys
from ..handle_blender_structs.node_handling import set_modifier_input
from ..nodes.geometry import Crosshatch, ScaleGrid
from ..min_nodes.geo_nodes.annotation.nodeScaleBox import AXIS_ITEM_NAMES
from .base import MiNObject


class Axes(MiNObject):
    min_type = min_keys.AXES
    TICK_STEP_PREFIX = "Tick Step"

    def init_obj(self):
        super().init_obj()
        modifier = self.object.modifiers.new("Microscopy Nodes Axes", "NODES")
        modifier.node_group = bpy.data.node_groups.new("Microscopy Nodes Axes", "GeometryNodeTree")
        self.init_gn()
        return self.object

    def _tick_step_input_name(self, dataset_model=None):
        if dataset_model is None:
            return f"{self.TICK_STEP_PREFIX} (unit)"
        return f"{self.TICK_STEP_PREFIX} ({dataset_model.unit_label})"

    def _nice_tick_step(self, extent_unit, target_ticks=6, min_ticks=3):
        max_extent = float(np.max(extent_unit))
        if max_extent <= 0:
            return 1.0

        nice = np.outer(
            np.array([1.0, 2.0, 5.0]),
            np.array([10.0 ** k for k in range(-6, 12)])
        ).ravel()

        tick_counts = max_extent / nice
        valid = tick_counts >= min_ticks

        if not np.any(valid):
            return float(max_extent)

        candidates = nice[valid]
        counts = tick_counts[valid]
        return float(candidates[np.argmin(np.abs(counts - target_ticks))])

    def set_holder(self, holder):
        scale_node = self.node_group.nodes["Scale Grid"]
        scale_node.inputs["Holder"].default_value = holder
        self.object.data.update()
        return
        
    def set_settings(self, dataset_model):
        initialize = self.object.parent is None
        tick_step_input_name = self._tick_step_input_name(dataset_model)
        for item in self.node_group.interface.items_tree:
            if item.item_type == 'SOCKET' and item.in_out == 'INPUT':
                if item.name.startswith(f"{self.TICK_STEP_PREFIX} ("):
                    item.name = tick_step_input_name
                    break
        _, _, dataset_extents = dataset_model.intermediate_bbox
        
        tick_step = self._nice_tick_step(dataset_extents)
        line_thickness = 0.25

        if initialize:
            self.object.location = dataset_extents / 2.0
            self.object.scale = np.maximum(dataset_extents, 1e-6)

        set_modifier_input(self.min_gn, tick_step_input_name, tick_step)
        set_modifier_input(self.min_gn, "Grid", True)
        set_modifier_input(self.min_gn, "Line thickness", line_thickness)
        for i in AXIS_ITEM_NAMES:
            set_modifier_input(self.min_gn, i, True)
        return

    def ensure_links_of_objects(self, dataset):
        return

    def init_gn(self):
        material = self.init_material_axes()
        self.ensure_material_slot(material)
        self.node_group.nodes.clear()
        with TreeBuilder.geometry(self.node_group, arrange=None, split_inputs=False) as tree:
            step = tree.inputs.float(f"{self.TICK_STEP_PREFIX} (unit)", 1.0, min_value=0.0)
            grid = tree.inputs.boolean("Grid", True)
            thickness = tree.inputs.float("Line thickness", 0.1, min_value=0.0)
            axes = g.CombineBundle({
                name: tree.inputs.boolean(name, True) for name in AXIS_ITEM_NAMES
            }).props(label="Axis Bundle")
            axes.node.name = "Axis Bundle"
            axes.node.location = (-650, -250)
            # Offer an optional tick shape, disconnected by default.
            Crosshatch().node.location = (-650, 150)
            scale = ScaleGrid(
                tick_step_unit=step, grid=grid, line_thickness=thickness,
                axis_bundle=axes.o.bundle, material=material,
            ).props(label="Scale Grid", width=260)
            scale.node.name = "Scale Grid"
            scale.node.location = (-50, 0)
            scale.o.geometry >> tree.outputs.geometry("Geometry")
            tree.nodes["Group Input"].location = (-900, 0)
            tree.nodes["Group Output"].location = (700, 0)

    def init_material_axes(self):
        mat = bpy.data.materials.get("axes")
        if mat is None:
            mat = bpy.data.materials.new("axes")

        mat.blend_method = "BLEND"
        mat.use_nodes = True
        mat.node_tree.nodes.clear()
        with TreeBuilder.shader(mat.node_tree, arrange="simple", split_inputs=False):
            normal = s.Attribute(attribute_name="orig_normal").o.vector
            view = s.VectorTransform.vector(
                s.CameraData().o.view_vector, convert_from="CAMERA", convert_to="OBJECT",
            )
            front = s.VectorMath.dot_product(normal, view).o.value < 0.0
            culling = s.Attribute(attribute_name="frontface culling").o.factor
            hide = s.Math.compare(front + culling, 2.0, 0.01)
            mix = s.MixShader(hide, s.Color(), s.TransparentBSDF())
            mix.node.inputs[1].show_expanded = True
            s.MaterialOutput(surface=mix)
        return mat
