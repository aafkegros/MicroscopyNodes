"""Build channel geometry directly in Blender trees. Callers own data and styling."""
import bpy
from nodebpy import TreeBuilder, geometry as g
from nodebpy.builder import FloatSocketGrid, GeometrySocket

from ...importing.preparation import SourceImport
from .import_node import ImportGroup, CustomImport, MicroscopyVolumeNode, MicroscopyLabelmaskNode
from . import affine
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
                  identifier: str, name: str, mesh: bool) -> ImportGroup:
    """Create an unbound import and its affine. The caller chooses which outputs to add to the bundle."""
    origin = tree.nodes["Group Input"].location
    fixed = {"Group Input", "Group Output", "Channel Bundle", "Join", "Set Material", frame.name}
    x = origin.x + 400
    y = min([origin.y + 300] + [n.location.y for n in tree.nodes if n.name not in fixed]) - 300
    node = tree.nodes.new((MicroscopyLabelmaskNode if mesh else MicroscopyVolumeNode).bl_idname)
    node.name = f"IMPORT_{identifier}"
    node["_MiN_unloaded"] = True
    node["_MiN_source_id"] = identifier
    node.label = name
    node.location = (x, y + 100)
    _show_import_controls(node)
    node.parent = frame
    return node


def _show_import_controls(node):
    """Keep the per-instance display controls and affine panel available."""
    for socket in node.inputs:
        socket.hide = socket.name not in ("Include", "Normalized", *affine.COEFFICIENTS)


def ensure_stream_group(node: ImportGroup, group):
    """Reconnect pre-streaming imports by name when upgrading their group definition."""
    from nodebpy.live import GroupLinks

    links = GroupLinks(node.node_tree)
    node.node_tree = group.create_group()
    links.restore(node.node_tree)
    _show_import_controls(node)


def apply_volume_metadata(node, metadata):
    node.inputs["VDB Minimum"].default_value = metadata["vdb_min"]
    node.inputs["VDB Maximum"].default_value = metadata["vdb_max"]
    node.inputs["Original Maximum"].default_value = metadata["data_max"]


def prepared_product(node: bpy.types.Node, source: SourceImport):
    """Select the prepared grid or mesh that can feed this Blender node."""
    artifact = source.products.get("grid" if "Grid" in node.outputs else "label_mesh")
    return artifact if artifact is not None and artifact.constructors else None


def bind_import(node: bpy.types.Node, source: SourceImport, holder: bpy.types.Object, origin) -> bool:
    """Bind this instance if its product is available. Leave Include and styling to the caller."""
    grid = "Grid" in node.outputs
    artifact = prepared_product(node, source)
    if artifact is None:
        return False
    group = ImportMicroscopyVolume if grid else ImportMicroscopyMeshes
    if (grid and "Vertex Offset" not in node.inputs) or (
            not grid and source.in_ram and "Mesh Slot" not in node.inputs):
        affine.check_writable(node)
        ensure_stream_group(node, group)
    affine.bind(node, group, source.data.holder_affine(origin))
    if grid:
        bind_grid_data(node, artifact)
    else:
        _write_import_inputs(node, {"Source": "Files", "Scale Mode": "Static Scale",
                                    "Mesher": source.mesher, "resolution": source.mesh_resolution,
                                    **artifact.constructors[0]})
        if not source.in_ram and "Mesh Slot" in node.inputs:
            node.inputs["Mesh Slot"].default_value = 0
    if isinstance(node, CustomImport):
        node.bound(source)
    else:
        node["_MiN_location"] = source.cache_option
        node["_MiN_cache_root"] = source.cache_root
    node["_MiN_source_id"] = source.identifier
    node["_MiN_binding_id"] = source.binding_id
    node.label = source.name
    if not node.inputs["Holder"].is_linked:
        node.inputs["Holder"].default_value = holder
    node.pop("_MiN_unloaded", None)
    return True


def bind_grid_data(node, artifact):
    """Switch storage without changing the instance's affine, label or display controls."""
    inputs = {"Source": "VDB", "Scale Mode": "Static Scale", **artifact.constructors[0]}
    node.inputs["Scale Mode"].hide = artifact.file_backed
    node.inputs["Grid Name"].default_value = "data"
    apply_volume_metadata(node, artifact.metadata)
    _write_import_inputs(node, inputs)


def _write_import_inputs(node, inputs):
    for key, value in inputs.items():
        socket = node.inputs.get("Frame" if key == "t" else key)
        if socket is None:
            continue
        if key == "cache_dir":
            try:
                if bpy.path.relpath(str(value)) in {"//", "//."}:
                    value = "/"
            except ValueError:
                pass
        if socket.type in {"STRING", "MENU"}:
            socket.default_value = str(value)
        else:
            try:
                socket.default_value = int(value)
            except (TypeError, ValueError, OverflowError):
                socket.default_value = str(value)


def _source(node):
    return node.outputs["Grid"] if "Grid" in node.outputs else node.outputs["Geometry"]


def _box_mask(node, identifier):
    source = _source(node)
    mask: MaskMesh | MaskGrid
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
    if socket is not None:
        tree.links.new(socket, target)
    return target
