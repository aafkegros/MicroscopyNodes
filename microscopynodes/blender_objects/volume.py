import bpy
from nodebpy import TreeBuilder, shader as s
import numpy as np

from nodebpy.builder import FloatSocketGrid

from .channels import VolumeChannel
from .editing import _GridImport
from .styles import VolumeShader, apply_volume_limits
from ..data_model import SourceModel
from .base import ChannelObject
from ..handle_blender_structs.node_handling import expand_node_ui
from ..handle_blender_structs.min_keys import min_keys
from ..nodes.geometry import ActiveGridPositions
from ..nodes import shader as ms
from .colormap import set_color_ramp_from_ch


class VolumeObject(_GridImport, ChannelObject):
    min_type = min_keys.VOLUME
    shader_y_step = 750
    gn_frame_label = "Volume"
    frame_color = (0.506, 0.537, 0.663)

    def add_channel(self, name: str, *, grid: FloatSocketGrid, source: SourceModel | None = None,
                    shader: VolumeShader | None = None) -> VolumeChannel:
        return self._editing.add(name, grid, source, shader)

    def replace_channel(self, name: str, *, grid: FloatSocketGrid,
                        shader: VolumeShader | None = None) -> VolumeChannel:
        return self._editing.replace(name, grid, shader)

    def infer_visibility(self):
        nodes = self.node_group.nodes
        links = self.node_group.links
        output = nodes.get("Group Output")
        output_socket = output.inputs["Geometry"]

        original_socket = output_socket.links[0].from_socket
        with TreeBuilder.geometry(self.node_group, arrange=None, split_inputs=False) as tree:
            active_points = ActiveGridPositions(grid_bundle=self.bundle_socket)
            active_points.node.name = "[visibility] Active Grid Positions"
            active_points.node.location = (1300, -100)
            tree.link(active_points.o.points, output_socket)

        try:
            bpy.context.view_layer.update()
            depsgraph = bpy.context.evaluated_depsgraph_get()
            evaluated_object = depsgraph.id_eval_get(self.object)
            evaluated_geometry = evaluated_object.evaluated_geometry()
            point_cloud = evaluated_geometry.pointcloud
            indices = self._read_vector_attribute(point_cloud, "ix").astype(int)
            if len(indices) == 0:
                return np.empty((0, 0, 0), dtype=bool)

            values = self._read_boolean_attribute(point_cloud, "value")
            mask = np.zeros(tuple(indices.max(axis=0) + 1), dtype=bool)
            mask[tuple(indices.T)] = values
            return mask
        finally:
            links.new(original_socket, output_socket)
            nodes.remove(active_points.node)

    def _read_vector_attribute(self, point_cloud, name):
        point_count = len(point_cloud.attributes["position"].data)
        if point_count == 0:
            return np.empty((0, 3), dtype=float)

        values = np.empty(point_count * 3, dtype=float)
        point_cloud.attributes[name].data.foreach_get("vector", values)
        return values.reshape((-1, 3))

    def _read_boolean_attribute(self, point_cloud, name):
        values = np.empty(len(point_cloud.attributes["position"].data), dtype=bool)
        point_cloud.attributes[name].data.foreach_get("value", values)
        return values

    def draw_histogram(self, tree, loc, width, hist):
        hist = np.asarray(hist)
        with TreeBuilder.shader(tree, arrange=None, split_inputs=False):
            histnode = s.FloatCurve().node
        histnode.location = loc
        histmap = histnode.mapping
        histnode.width = width
        histnode.label = 'Histogram (non-interactive)' 
        histnode.name = '[Histogram]'
        histnode.inputs.get('Factor').hide = True
        histnode.inputs.get('Value').hide = True
        histnode.outputs.get('Value').hide = True

        histnorm = hist / np.max(hist)
        if len(histnorm) > 150:
            histnorm = binned_statistic_sum(np.arange(len(histnorm)), histnorm, bins=150)
            histnorm /= np.max(histnorm) 
        for ix, val in enumerate(histnorm):
            if ix == 0:
                histmap.curves[0].points[-1].location = ix/len(histnorm), val
                histmap.curves[0].points.new((ix + 0.9)/len(histnorm), val)
            if ix==len(histnorm)-1:
                histmap.curves[0].points[-1].location = ix/len(histnorm), val
            else:
                histmap.curves[0].points.new(ix/len(histnorm), val)
                histmap.curves[0].points.new((ix + 0.9)/len(histnorm), val)
            histmap.curves[0].points[ix].handle_type = 'VECTOR'
        return histnode

    def update_histogram(self, ch, histogram):
        tree = self.object.data.materials[0].node_tree
        nodes = tree.nodes
        old = nodes.get(f'[Histogram_{ch.identifier}]')
        if old is not None:
            new = self.draw_histogram(tree, old.location, old.width, histogram)
            name = old.name
            new.label, new.parent = old.label, old.parent
            nodes.remove(old)
            new.name = name

    def update_material(self, mat, ch):
        nodes = mat.node_tree.nodes
        metadata = ch.import_for(self.min_type).metadata

        color_lut = nodes.get(f'[color_lut_{ch.identifier}]')
        if color_lut is not None:
            set_color_ramp_from_ch(ch, color_lut)

        if metadata:
            self.update_histogram(ch, metadata["histogram"])

        apply_volume_limits(nodes, ch.identifier, ch.viz.contrast_limits, ch.viz.opacity)
        microscopy_shading = nodes.get(f'[microscopy_shading_{ch.identifier}]')
        if microscopy_shading is not None:
            microscopy_shading.inputs["Emission / Scattering"].default_value = float(not ch.viz.emission)
        return

    def init_channel_shader(self, mat, ch):
        mat.use_nodes = True
        metadata = ch.import_for(self.min_type).metadata
        y = -self.shader_y_step * ch.slot
        low = metadata["threshold"]
        high = metadata.get("threshold_upper", 1.0)

        with TreeBuilder.shader(mat.node_tree, arrange=None, split_inputs=False):
            attribute = s.Attribute(attribute_name=ch.name).props(label=ch.name)
            attribute.node.name = f"[channel_load_{ch.identifier}]"
            attribute.node.location = (-1600, y)
            contrast = s.ColorRamp(
                attribute.o.factor, items=[(low, (1, 1, 1, 0)), (high, (1, 1, 1, 1))],
            ).props(label="Color contrast Limits", width=1000, hide_outputs=["Color"])
            contrast.node.name = f"[contrast_limits_{ch.identifier}]"
            contrast.node.location = (-1200, y + 40)
            expand_node_ui(contrast.node)
            limits = s.ColorRamp(
                attribute.o.factor, items=[(low, (0, 0, 0, 0)), (1, (0, 0, 0, 1))],
            ).props(label="Alpha Limits", width=1000, hide_outputs=["Color"])
            limits.node.name = f"[alpha_limits_{ch.identifier}]"
            limits.node.location = (-1200, y - 150)
            alpha = ms.VolumeAlpha(value=limits.o.alpha, alpha_multiplier=10).props(width=300)
            alpha.node.name = f"[volume_alpha_{ch.identifier}]"
            alpha.node.location = (-300, y - 120)
            expand_node_ui(alpha.node)
            lut = s.ColorRamp(contrast.o.alpha).props(width=300, hide_outputs=["Alpha"])
            lut.node.name = f"[color_lut_{ch.identifier}]"
            lut.node.location = (-300, y + 120)
            shading = ms.MicroscopyShading(
                color=lut.o.color,
                alpha=alpha.o.alpha,
                alpha_intensity_coupling=alpha.o.alpha_intensity_coupling,
                emission_scattering=float(not ch.viz.emission),
            ).props(width=300)
            shading.node.name = f"[microscopy_shading_{ch.identifier}]"
            shading.node.location = (150, y)
            for socket in (shading.i.color, shading.i.alpha, shading.i.alpha_intensity_coupling):
                socket.socket.hide_value = True
            expand_node_ui(shading.node)

        apply_volume_limits(mat.node_tree.nodes, ch.identifier, ch.viz.contrast_limits, ch.viz.opacity)
        frame, _ = self.add_ch_to_shader(mat, ch, shading.o.shader.socket)
        for branch in (attribute, contrast, limits, alpha, lut, shading):
            branch.node.parent = frame
        if "histogram" in metadata:
            histogram = self.draw_histogram(mat.node_tree, (-1200, y + 300), 1000, metadata["histogram"])
            histogram.name = f"[Histogram_{ch.identifier}]"
            histogram.parent = frame


# simplified version of https://github.com/scipy/scipy/blob/v1.16.2/scipy/stats/_binned_statistic.py
def binned_statistic_sum(x, values, bins):
    x = np.asarray(x)
    values = np.asarray(values)
    bins = np.linspace(x.min(), x.max(), bins + 1)  # bin edges
    bin_indices = np.searchsorted(bins, x, side='right') - 1
    bin_indices = np.clip(bin_indices, 0, bins.size - 2)
    
    sums = np.zeros(bins.size - 1, dtype=values.dtype)
    np.add.at(sums, bin_indices, values)  # sum values in each bin
    return sums
