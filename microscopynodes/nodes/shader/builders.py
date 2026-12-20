"""Build shader branches in live Blender material trees using nodebpy."""
import bpy
from nodebpy import TreeBuilder, shader as s
from nodebpy.builder import ShaderSocket

from ...handle_blender_structs.node_handling import expand_node_ui
from . import AddShaders, FilterGeometryByAttribute, MicroscopyShading, RemapObjectID, VolumeAlpha
from .histogram import draw_histogram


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


def volume_branch(frame: bpy.types.NodeFrame, *, name: str, identifier: str, slot: int,
                  low: float, high: float = 1., histogram=None) -> ShaderSocket:
    """Build intensity and alpha controls and return the unconnected volume shader."""
    tree = frame.id_data
    y = -750 * slot
    with TreeBuilder.shader(tree, clear=False, arrange=None, split_inputs=False):
        attribute = s.Attribute(attribute_name=name).props(label=name)
        attribute.node.name = f"[channel_load_{identifier}]"
        attribute.node.location = (-1600, y)
        contrast = s.ColorRamp(
            attribute.o.factor, items=[(low, (1, 1, 1, 0)), (high, (1, 1, 1, 1))],
        ).props(label="Color contrast Limits", width=1000, hide_outputs=["Color"])
        contrast.node.name = f"[contrast_limits_{identifier}]"
        contrast.node.location = (-1200, y + 40)
        expand_node_ui(contrast.node)
        limits = s.ColorRamp(
            attribute.o.factor, items=[(low, (0, 0, 0, 0)), (1, (0, 0, 0, 1))],
        ).props(label="Alpha Limits", width=1000, hide_outputs=["Color"])
        limits.node.name = f"[alpha_limits_{identifier}]"
        limits.node.location = (-1200, y - 150)
        alpha = VolumeAlpha(value=limits.o.alpha, alpha_multiplier=10).props(width=300)
        alpha.node.name = f"[volume_alpha_{identifier}]"
        alpha.node.location = (-300, y - 120)
        expand_node_ui(alpha.node)
        lut = s.ColorRamp(contrast.o.alpha).props(width=300, hide_outputs=["Alpha"])
        lut.node.name = f"[color_lut_{identifier}]"
        lut.node.location = (-300, y + 120)
        shading = MicroscopyShading(
            color=lut.o.color,
            alpha=alpha.o.alpha,
            alpha_intensity_coupling=alpha.o.alpha_intensity_coupling,
        ).props(width=300)
        shading.node.name = f"[microscopy_shading_{identifier}]"
        shading.node.location = (150, y)
        for socket in (shading.i.color, shading.i.alpha, shading.i.alpha_intensity_coupling):
            socket.socket.hide_value = True
        expand_node_ui(shading.node)
    for part in (attribute, contrast, limits, alpha, lut, shading):
        part.node.parent = frame
    if histogram is not None:
        display = draw_histogram(tree, histogram, location=(-1200, y + 300))
        display.name = f"[Histogram_{identifier}]"
        display.parent = frame
    return shading.o.shader


def mesh_branch(frame: bpy.types.NodeFrame, *, name: str, identifier: str, slot: int,
                label_count: int | None = None) -> ShaderSocket:
    """Filter the surface by channel attribute and optionally color by instance ID."""
    tree = frame.id_data
    y = -500 * slot
    with TreeBuilder.shader(tree, clear=False, arrange=None, split_inputs=False):
        attribute = s.Attribute(attribute_name=name).props(label=name)
        attribute.node.name = f"[channel_load_{identifier}]"
        attribute.node.location = (-600, y)
        lut = s.ColorRamp(factor=1.0).props(width=300, hide_outputs=["Alpha"])
        lut.node.name = f"[color_lut_{identifier}]"
        lut.node.location = (-200, y)
        principled = s.PrincipledBSDF(
            base_color=lut.o.color, emission_color=lut.o.color, alpha=0.8,
        )
        principled.node.name = f"[{identifier}] principled"
        principled.node.location = (240, y)
        filtered = FilterGeometryByAttribute(
            shader=principled, attribute=attribute.o.factor,
        ).props(label="Filter Geometry by Attribute")
        filtered.node.name = f"[filter_geometry_by_attribute_{identifier}]"
        filtered.node.location = (680, y - 65)
        if label_count is not None:
            oid = s.Attribute(attribute_name="oid", attribute_type="INSTANCER")
            oid.node.name = f"[oid_{identifier}]"
            oid.node.location = (-760, y - 35)
            oid.node.parent = frame
            remap = RemapObjectID(value=oid.o.factor, objects=label_count)
            remap.node.name = f"[remap_oid_{identifier}]"
            remap.node.location = (-420, y - 35)
            remap.node.parent = frame
            tree.links.new(remap.o.fac.socket, lut.i.factor.socket)
    for part in (attribute, lut, principled, filtered):
        part.node.parent = frame
    return filtered.o.shader
