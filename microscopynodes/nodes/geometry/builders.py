"""Build channel geometry directly in Blender trees. Callers own data and styling."""
import bpy
from nodebpy import TreeBuilder, geometry as g
from nodebpy.builder import FloatSocketGrid, GeometrySocket

from . import ImportMicroscopyMeshes, ImportMicroscopyVolume, JoinMicroscopyGridsAndMeshes, MaskGrid, MaskMesh


def initialize(tree: bpy.types.GeometryNodeTree, frame: bpy.types.NodeFrame):
    """Set up the shared output path on a new modifier tree."""
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    with TreeBuilder.geometry(tree, clear=False, arrange=None, split_inputs=False) as builder:
        inputs = g.GroupInput()
        inputs.node.location = (-900, 0)
        bundle = g.CombineBundle()
        bundle.node.name = "Channel Bundle"
        bundle.node.location = (650, -100)
        join = JoinMicroscopyGridsAndMeshes(channel_bundle=bundle.o.bundle)
        join.node.name = "Join"
        join.node.location = (850, -100)
        material = g.SetMaterial(geometry=join.o.geometry)
        material.node.name = "Set Material"
        material.node.location = (1100, -100)
        output = g.GroupOutput()
        output.node.location = (1400, -100)
        builder.link(material.o.geometry, output.node.inputs["Geometry"])
    for part in (inputs, bundle, join, material, output):
        part.node.parent = frame


def create_import(tree: bpy.types.GeometryNodeTree, frame: bpy.types.NodeFrame, *,
                  identifier: str, name: str, mesh: bool) -> bpy.types.GeometryNodeGroup:
    """Create an unbound import and its affine. The caller chooses which outputs to add to the bundle."""
    origin = tree.nodes["Group Input"].location
    fixed = {"Group Input", "Group Output", "Channel Bundle", "Join", "Set Material", frame.name}
    x = origin.x + 400
    y = min([origin.y + 300] + [n.location.y for n in tree.nodes if n.name not in fixed]) - 300
    group = ImportMicroscopyMeshes if mesh else ImportMicroscopyVolume
    with TreeBuilder.geometry(tree, clear=False, arrange=None, split_inputs=False):
        matrix = g.CombineMatrix()
        node = group(include=True, channel_affine_matrix=matrix.o.matrix).node
    node.name = f"IMPORT_{identifier}"
    node["_MiN_unloaded"] = True
    node["_MiN_source_id"] = identifier
    node.label = name
    node.location = (x, y + 100)
    _show_import_controls(node)
    affine = matrix.node
    affine.name = f"channel_affine_{identifier}"
    affine.label = f"{name} affine"
    affine.location = (x - 180, y - 90)
    for socket in affine.inputs:
        socket.hide = True
    node.parent = affine.parent = frame
    return node


def _show_import_controls(node):
    for socket in node.inputs:
        socket.hide = socket.name not in ("Include", "Normalized")


def ensure_grid_group(node: bpy.types.GeometryNodeGroup):
    """Reconnect pre-streaming imports by name when upgrading their group definition."""
    if "Vertex Offset" in node.inputs:
        return
    from nodebpy.live import GroupLinks

    links = GroupLinks(node.node_tree)
    node.node_tree = ImportMicroscopyVolume.create_group()
    links.restore(node.node_tree)
    _show_import_controls(node)


def apply_volume_metadata(node, metadata):
    node.inputs["VDB Minimum"].default_value = metadata["vdb_min"]
    node.inputs["VDB Maximum"].default_value = metadata["vdb_max"]
    node.inputs["Original Maximum"].default_value = metadata["data_max"]
    node.inputs["Grid Name"].default_value = "data"


def _source(node):
    return node.outputs["Grid"] if "Grid" in node.outputs else node.outputs["Geometry"]


def _box_mask(node, identifier):
    source = _source(node)
    x, y = node.location
    with TreeBuilder.geometry(node.id_data, clear=False, arrange=None, split_inputs=False):
        if source.type == "GEOMETRY":
            mask = MaskMesh(mesh=GeometrySocket(source), with_="Box")
            mask.node.location = (x + 170, y - 100)
        else:
            mask = MaskGrid(grid=FloatSocketGrid(source), with_="Box").props(width=280)
            mask.node.location = (x + 360, y - 20)
    mask.node.name = f"SLICE_CUBE_{identifier}"
    mask.node.parent = node.parent
    return mask.node


def slice_anchor(node: bpy.types.Node, identifier: str, *, enabled: bool) -> bpy.types.NodeSocket:
    """Keep the downstream socket stable when switching slice modes."""
    tree = node.id_data
    anchor = tree.nodes.new("NodeReroute")
    anchor.name = f"SLICE_OUTPUT_{identifier}"
    anchor.parent = node.parent
    anchor.location = (node.location.x + 660, node.location.y)
    source = _box_mask(node, identifier).outputs["Inside Mask"] if enabled else _source(node)
    tree.links.new(source, anchor.inputs[0])
    return anchor.outputs[0]


def configure_slicing(node, identifier, target, slice_cube, enabled):
    """Edit only the managed connection, keeping any downstream processing intact."""
    tree = node.id_data
    slicer = tree.nodes.get(f"SLICE_CUBE_{identifier}")
    if target is None or not target.is_linked or target.links[0].from_node not in (node, slicer):
        return
    if enabled:
        if slicer is None:
            slicer = _box_mask(node, identifier)
        slicer.inputs["Object"].default_value = slice_cube
        source = slicer.outputs["Inside Mask"]
    else:
        source = _source(node)
    if target.links[0].from_socket != source:
        tree.links.new(source, target)
    if slicer is not None and not enabled and not any(s.is_linked for s in slicer.outputs):
        tree.nodes.remove(slicer)


def grid_to_mesh(grid: FloatSocketGrid, *, identifier: str, threshold: float) -> g.GridToMesh:
    """Build the default isosurface and return its nodebpy inputs and outputs."""
    anchor = grid.node
    with TreeBuilder.geometry(anchor.id_data, clear=False, arrange=None, split_inputs=False):
        mesher = g.GridToMesh(grid=grid, threshold=threshold)
        mesher.node.name = f"GRID_TO_MESH_{identifier}"
        mesher.node.location = (anchor.location.x + 90, anchor.location.y - 100)
        mesher.node.parent = anchor.parent
    return mesher


def add_bundle_input(tree: bpy.types.GeometryNodeTree, name: str, socket: bpy.types.NodeSocket | None,
            *, grid: bool) -> bpy.types.NodeSocket:
    """Return the new bundle socket, including empty entries created from the menu."""
    combine = tree.nodes["Channel Bundle"]
    item = combine.bundle_items.new("FLOAT" if grid else "GEOMETRY", name)
    target = combine.inputs[item.name]
    if socket is None:
        # Give an empty channel a visible connection point in the node editor.
        anchor = tree.nodes.new("NodeReroute")
        anchor.name = f"CHANNEL_INPUT_{target.identifier}"
        anchor.label = name
        anchor.parent = combine.parent
        anchor.location = (combine.location.x - 180, combine.location.y - 36 * len(combine.bundle_items))
        socket = anchor.outputs[0]
    tree.links.new(socket, target)
    return target
