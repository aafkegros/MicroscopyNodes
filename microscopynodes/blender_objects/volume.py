from nodebpy.builder import FloatSocketGrid

from .base import ChannelObject, _BranchDefaults
from .channels import VolumeChannel
from .editing import _GridImport
from ..data_model import VolumeShader
from ..handle_blender_structs.min_keys import min_keys
from ..nodes.shader.builders import volume_branch
from ..nodes.shader.histogram import update_histogram


class VolumeObject(_GridImport, ChannelObject[VolumeChannel]):
    _channel_type = VolumeChannel
    min_type = min_keys.VOLUME
    gn_frame_label = "Volume"
    frame_color = (0.506, 0.537, 0.663)

    def add_channel(self, name: str, *, grid: FloatSocketGrid,
                    shader: VolumeShader | None = None, _defaults: _BranchDefaults | None = None) -> VolumeChannel:
        """Add a grid and shader to this bundle."""
        return self._add_channel(name, self._channel_socket(grid, shader), shader, _defaults)

    def _from_import(self, viz, socket, defaults):
        return self.add_channel(viz.name, grid=FloatSocketGrid(socket), shader=viz.volume_shader,
                                _defaults=defaults)

    def replace_channel(self, name: str, *, grid: FloatSocketGrid,
                        shader: VolumeShader | None = None) -> VolumeChannel:
        return self._editing.replace(name, grid, shader)

    def build_shader(self, frame, name, identifier, slot, metadata, style):
        return volume_branch(frame, name=name, identifier=identifier, slot=slot, style=style,
                             low=metadata.get("threshold", 0.), high=metadata.get("threshold_upper", 1.),
                             histogram=metadata.get("histogram"))

    def update_material(self, branch, ch, viz):
        super().update_material(branch, ch, viz)
        grid = ch.products.get("grid")
        if grid is not None and "histogram" in grid.metadata:
            update_histogram(branch.node_tree, ch.identifier, grid.metadata["histogram"])
