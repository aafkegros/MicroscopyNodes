"""Build shader branches in live Blender material trees using nodebpy."""
from dataclasses import dataclass
from uuid import uuid4

import bpy
from numpy.typing import ArrayLike
from nodebpy import TreeBuilder, shader as s
from nodebpy.builder import ShaderSocket
from nodebpy.types import InputFloat

from ...handle_blender_structs.node_handling import expand_node_ui
from ...blender_objects.colormap import configure_label_colors
from ...data_model import MeshShader, VolumeShader
from . import AddShaders, FilterGeometryByAttribute, RemapObjectID, mesh_shader, volume_shader
from .histogram import draw_histogram


@dataclass(frozen=True)
class BranchDefaults:
    """One-time shader inputs from the prepared data and the requested layout."""
    identifier: str
    slot: int
    low: float = 0.
    high: float = 1.
    histogram: ArrayLike | None = None
    label_count: int | None = None


def initialize(tree: bpy.types.ShaderNodeTree, frame: bpy.types.NodeFrame, *, count: int, volume: bool):
    """Build the shared output path on a new material."""
    with TreeBuilder.shader(tree, clear=False, arrange=None, split_inputs=False):
        combined = AddShaders(count).props(width=100)
        combined.node.name = "Add Shaders"
        combined.node.location = (620 if volume else 980, 0)
        expand_node_ui(combined.node)
        if volume:
            output = s.MaterialOutput(volume=combined.o.shader, is_active_output=True)
        else:
            output = s.MaterialOutput(surface=combined.o.shader, is_active_output=True)
        output.node.name = "Material Output"
        output.node.location = (1500 if volume else 1400, 0)
        combined.node.parent = output.node.parent = frame


def ensure_capacity(tree: bpy.types.ShaderNodeTree, count: int):
    combined = tree.nodes.get("Add Shaders")
    if combined is not None and len(combined.inputs) < count:
        combined.node_tree = AddShaders.create_group(count)


def branch_frame(tree: bpy.types.ShaderNodeTree, *, identifier: str, name: str,
                 bundle_socket: str) -> bpy.types.NodeFrame:
    """Bind the new branch to its bundle entry independently of material slot order."""
    frame = tree.nodes.new("NodeFrame")
    frame.name = f"[frame_{identifier}]"
    frame["_MiN_source_id"] = identifier
    frame["_MiN_bundle_socket"] = bundle_socket
    frame.label = name
    frame.use_custom_color = True
    frame.color = (0., 0., 0.)
    frame.label_size = 50
    frame.shrink = True
    frame.parent = tree.nodes["Add Shaders"].parent
    return frame


def connect_branch(shader: ShaderSocket, preferred_slot: int):
    """Use a free input on the live combiner, preserving manual slot changes."""
    tree = shader.node.id_data
    combined = tree.nodes["Add Shaders"]
    inputs = combined.inputs
    target = inputs[preferred_slot] if preferred_slot < len(inputs) else None
    if target is None or target.is_linked:
        target = next((socket for socket in inputs if not socket.is_linked), None)
    if target is None:
        ensure_capacity(tree, len(inputs) + 1)
        target = combined.inputs[-1]
    tree.links.new(shader.socket, target)


def _place(node, frame, name, location):
    """Apply managed naming and layout only inside channel materials."""
    node.name = name
    node.location = location
    node.parent = frame


def volume_branch(frame: bpy.types.NodeFrame, *, name: str, identifier: str, slot: int,
                  style: VolumeShader, low: float, high: float = 1., histogram=None) -> ShaderSocket:
    """Read the named grid and arrange a volume shader in the channel frame."""
    y = -750 * slot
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
    y = -500 * slot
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


def add_branch(tree: bpy.types.ShaderNodeTree, target: bpy.types.NodeSocket,
               style: VolumeShader | MeshShader, defaults: BranchDefaults | None) -> None:
    """Connect the shader for a live bundle input, retaining existing slot assignments."""
    if defaults is None:
        inputs = tree.nodes["Add Shaders"].inputs
        slot = next((i for i, inp in enumerate(inputs) if not inp.is_linked), len(inputs))
        defaults = BranchDefaults("out_" + uuid4().hex[:12], slot)
    frame = branch_frame(tree, identifier=defaults.identifier, name=target.name,
                         bundle_socket=target.identifier)
    if isinstance(style, VolumeShader):
        shader = volume_branch(
            frame, name=target.name, identifier=defaults.identifier, slot=defaults.slot, style=style,
            low=defaults.low, high=defaults.high, histogram=defaults.histogram,
        )
    else:
        shader = mesh_branch(
            frame, name=target.name, identifier=defaults.identifier, slot=defaults.slot, style=style,
            label_count=defaults.label_count,
        )
    connect_branch(shader, defaults.slot)
