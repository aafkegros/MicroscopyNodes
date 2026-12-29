"""Build shader branches in live Blender material trees using nodebpy."""
from dataclasses import dataclass, replace
from uuid import uuid4

import bpy
from numpy.typing import ArrayLike
from nodebpy import TreeBuilder, shader as s
from nodebpy.builder import ShaderSocket
from nodebpy.types import InputFloat

from ...blender.constants import MESH_ATTRIBUTE
from ...blender.layout import expand_node_ui
from ...materials.slicing import insert_slicing, slicing_node
from ...materials.colormap import configure_label_colors
from ...models import MeshShader, VolumeShader
from ...models.shader import default_colormap
from . import AddShaders, FilterGeometryByAttribute, RemapObjectID, mesh_shader, volume_shader
from .histogram import draw_histogram


@dataclass(frozen=True)
class BranchDefaults:
    """One-time shader inputs from prepared data."""
    low: float = 0.
    high: float = 1.
    histogram: ArrayLike | None = None
    label_count: int | None = None


class _MixedSurfaceShaders(AddShaders):
    """Pass through the volume boundary once, independent of mesh channel count."""

    _name = "Add Shaders (Mixed Surface)"

    def _combine(self, tree):
        combined = super()._combine(tree)
        mesh = s.Attribute(attribute_name=MESH_ATTRIBUTE)
        return s.MixShader(mesh.o.factor, s.TransparentBSDF(), combined).o.shader


def _available_slot(combined) -> int:
    """Reuse a gap or extend the same node so links and animation paths stay intact."""
    for index, socket in enumerate(combined.inputs):
        if not socket.is_linked:
            return index
    index = len(combined.inputs)
    group = _MixedSurfaceShaders if combined.node_tree.name.startswith(_MixedSurfaceShaders._name) else AddShaders
    combined.node_tree = group.create_group(index + 1)
    return index


def _new_combiner(tree, frame):
    with TreeBuilder.shader(tree, clear=False, arrange=None, split_inputs=False):
        node = AddShaders(1).props(width=100).node
        node.name = "Add Shaders"
        node.parent = frame
        expand_node_ui(node)
        return node


def initialize(tree: bpy.types.ShaderNodeTree, frame: bpy.types.NodeFrame):
    """Leave the first combiner unassigned until a channel supplies its type."""
    with TreeBuilder.shader(tree, clear=False, arrange=None, split_inputs=False):
        output = s.MaterialOutput(is_active_output=True).node
        output.name = "Material Output"
        output.location = (2220, 500)
        output.parent = frame
    _new_combiner(tree, frame).location = (1120, 0)


def combiner(tree, *, volume: bool):
    """Follow the actual material output link, independent of channel creation order."""
    output = tree.get_output_node("ALL")
    if output is None:
        return None
    target = output.inputs["Volume" if volume else "Surface"]
    slicer = slicing_node(target)
    if slicer is not None:
        target = slicer.inputs["Shader"]
    if target.is_linked:
        node = target.links[0].from_node
        if node.type == "GROUP" and node.node_tree and node.node_tree.name.startswith("Add Shaders"):
            return node
    return None


def ensure_combiner(tree, *, volume: bool):
    combined = combiner(tree, volume=volume)
    if combined is not None:
        return combined
    output = tree.get_output_node("ALL")
    if output is None:
        raise ValueError("No active material output")
    target = output.inputs["Volume" if volume else "Surface"]
    if target.is_linked:
        raise ValueError(f"Material {target.name} already has a custom shader")
    combined = tree.nodes["Add Shaders"]
    if combined.outputs[0].is_linked or any(i.is_linked for i in combined.inputs):
        combined = _new_combiner(tree, output.parent)
    # Separate columns prevent tall combiners from overlapping as inputs grow.
    combined.location = (1120, 0) if volume else (1430, 1150)
    tree.links.new(combined.outputs[0], target)
    surface = combiner(tree, volume=False)
    if surface is not None and combiner(tree, volume=True) is not None:
        surface.node_tree = _MixedSurfaceShaders.create_group(len(surface.inputs))
    other = slicing_node(output.inputs["Surface" if volume else "Volume"])
    if other is not None:
        coords = other.inputs["Slicing Object"]
        if coords.is_linked and coords.links[0].from_node.type == "TEX_COORD":
            insert_slicing(tree, coords.links[0].from_node.object)
    return combined


def branch_frame(tree: bpy.types.ShaderNodeTree, *, identifier: str, name: str,
                 bundle_socket: str) -> bpy.types.NodeFrame:
    """Bind the new branch to its bundle entry independently of material slot order."""
    frame = tree.nodes.new("NodeFrame")
    frame.name = f"[frame_{identifier}]"
    frame["_MiN_branch_id"] = identifier
    frame["_MiN_bundle_socket"] = bundle_socket
    frame.label = name
    frame.use_custom_color = True
    frame.color = (0., 0., 0.)
    frame.label_size = 50
    frame.shrink = True
    frame.parent = tree.nodes["Add Shaders"].parent
    return frame


def _place(node, frame, name, location):
    """Apply managed naming and layout only inside channel materials."""
    node.name = name
    node.location = location
    node.parent = frame


def volume_branch(frame: bpy.types.NodeFrame, *, name: str, identifier: str, slot: int,
                  style: VolumeShader, low: float, high: float = 1., histogram=None) -> ShaderSocket:
    """Read the named grid and arrange a volume shader in the channel frame."""
    y = -900 * slot
    with TreeBuilder.shader(frame.id_data, clear=False, arrange=None, split_inputs=False):
        attribute = s.Attribute(attribute_name=name).props(label=name)
        nodes = volume_shader(
            intensity=attribute.o.factor, colormap=style.colormap,
            contrast_limits=style.contrast_limits if style.contrast_limits is not None else (low, min(high, 1.)),
            alpha_limits=style.alpha_limits if style.alpha_limits is not None else (low, 1.),
            opacity=style.opacity if style.opacity is not None else 1.,
            alpha_mode=style.alpha_mode if style.alpha_mode is not None else "Linear Alpha",
            emission=style.emission is not False,
        )
        if histogram is not None:
            _place(draw_histogram(histogram), frame, f"[Histogram_{identifier}]", (-1200, y + 300))
    _place(attribute.node, frame, f"[channel_load_{identifier}]", (-1600, y))
    _place(nodes.contrast.node, frame, f"[contrast_limits_{identifier}]", (-1200, y + 40))
    _place(nodes.alpha_ramp.node, frame, f"[alpha_limits_{identifier}]", (-1200, y - 150))
    _place(nodes.volume_alpha.node, frame, f"[volume_alpha_{identifier}]", (-300, y - 120))
    _place(nodes.color_lut.node, frame, f"[color_lut_{identifier}]", (-300, y + 120))
    _place(nodes.shading.node, frame, f"[microscopy_shading_{identifier}]", (150, y))
    return nodes.shader


def mesh_branch(frame: bpy.types.NodeFrame, *, name: str, identifier: str, slot: int,
                style: MeshShader, label_count: int | None = None) -> ShaderSocket:
    """Keep the geometry selection attribute independent of the coloring signal."""
    # Mesh branches grow upwards, volume branches downwards.
    y = 1150 + 900 * slot
    with TreeBuilder.shader(frame.id_data, clear=False, arrange=None, split_inputs=False):
        attribute = s.Attribute(attribute_name=name).props(label=name)
        intensity: InputFloat = 1.
        remap = None
        if label_count is not None:
            oid = s.Attribute(attribute_name="oid", attribute_type="INSTANCER")
            remap = RemapObjectID(value=oid.o.factor, objects=label_count)
            _place(oid.node, frame, f"[oid_{identifier}]", (-760, y - 35))
            _place(remap.node, frame, f"[remap_oid_{identifier}]", (-420, y - 35))
            intensity = remap.o.fac
        if style.attribute is not None:
            signal = s.Attribute(attribute_name=style.attribute)
            _place(signal.node, frame, f"[signal_{identifier}]", (-430, y))
            intensity = signal.o.factor
        nodes = mesh_shader(intensity, colormap=style.colormap, emission=style.emission is not False)
        if remap is not None:
            configure_label_colors(remap.node, nodes.color_lut.node.color_ramp)
        filtered = FilterGeometryByAttribute(
            shader=nodes.shader, attribute=attribute.o.factor,
        ).props(label="Filter Geometry by Attribute")
    _place(attribute.node, frame, f"[channel_load_{identifier}]", (-600, y))
    _place(nodes.color_lut.node, frame, f"[color_lut_{identifier}]", (-200, y))
    _place(nodes.principled.node, frame, f"[{identifier}] principled", (240, y))
    _place(filtered.node, frame, f"[filter_geometry_by_attribute_{identifier}]", (680, y - 65))
    return filtered.o.shader


def add_branch(combined: bpy.types.ShaderNodeGroup, target: bpy.types.NodeSocket,
               style: VolumeShader | MeshShader | None = None, defaults: BranchDefaults | None = None) -> None:
    """Connect the shader for a live bundle input, retaining existing slot assignments."""
    if style is None:
        style = VolumeShader() if target.type == "VALUE" else MeshShader()
    if style.colormap is None:
        index = list(target.node.inputs).index(target)
        style = replace(style, colormap=default_colormap(index))
    tree = combined.id_data
    slot = _available_slot(combined)
    identifier = "out_" + uuid4().hex[:12]
    defaults = defaults or BranchDefaults()
    frame = branch_frame(tree, identifier=identifier, name=target.name,
                         bundle_socket=target.identifier)
    if isinstance(style, VolumeShader):
        shader = volume_branch(
            frame, name=target.name, identifier=identifier, slot=slot, style=style,
            low=defaults.low, high=defaults.high, histogram=defaults.histogram,
        )
    else:
        shader = mesh_branch(
            frame, name=target.name, identifier=identifier, slot=slot, style=style,
            label_count=defaults.label_count,
        )
    tree.links.new(shader.socket, combined.inputs[slot])
