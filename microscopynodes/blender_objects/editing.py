"""Scoped edits to a live representation. No persistent Python graph or registry."""
from contextlib import contextmanager

import bpy
from nodebpy import TreeBuilder, geometry as g
from nodebpy.builder import FloatSocketGrid

from ..blender_state.sources import ImportedSource
from ..io.artifacts import ChannelImportModel
from ..data_model import SourceImport, SourceModel, unique_channel_name, validate_channel_name
from ..nodes.geometry import ImportMicroscopyVolume, builders as geometry
from ..handle_blender_structs.node_handling import get_min_gn
from .channels import VolumeChannel


def _wrap_import(node: bpy.types.Node) -> ImportMicroscopyVolume:
    """Adopt a live import instance without rebuilding its tree or resetting inputs."""
    if not isinstance(node, bpy.types.GeometryNodeGroup) or node.node_tree is None:
        raise TypeError(f"{node.name!r} is not a geometry group instance")
    for sockets, required in (
        (node.inputs, {"Holder": "OBJECT", "Include": "BOOLEAN", "Normalized": "BOOLEAN",
                       "original_path": "STRING", "channel_ix": "INT"}),
        (node.outputs, {"Volume": "GEOMETRY", "Grid": "VALUE"}),
    ):
        for name, kind in required.items():
            socket = sockets.get(name)
            if socket is None or socket.type != kind:
                raise ValueError(f"{node.name!r} needs a {kind} socket named {name!r} for Import Microscopy Volume")
    # nodebpy 530.0.3 has no public typed constructor for an existing instance.
    wrapped = ImportMicroscopyVolume._from_node(node)
    if not isinstance(wrapped.o.grid, FloatSocketGrid):
        raise ValueError(f"{node.name!r} must output a float grid")
    return wrapped


def _depends_on(tree, target, visited):
    if tree == target:
        return True
    if tree in visited:
        return False
    visited.add(tree)
    for node in tree.nodes:
        if node.bl_idname == "GeometryNodeObjectInfo":
            obj = node.inputs["Object"].default_value
            modifier = get_min_gn(obj) if obj else None
            if modifier and modifier.node_group and _depends_on(modifier.node_group, target, visited):
                return True
    return False


class _EditSession:
    """Temporary work for a single with block. Blender owns the edited graph."""

    def __init__(self, obj) -> None:
        self.dataset = obj.dataset
        self.obj = obj
        self.node_tree = obj.node_tree
        self._pending: dict[bpy.types.Node, SourceImport] = {}

    def read_grid(self, channel: VolumeChannel) -> FloatSocketGrid:
        if not isinstance(channel, VolumeChannel):
            raise TypeError("Expected a volume channel")
        source = channel._representation
        if source.node_tree == self.node_tree:
            return channel.grid
        if _depends_on(source.node_tree, self.node_tree, set()):
            raise ValueError("Reading this grid would create an object dependency cycle")
        volume = g.ObjectInfo(object=source.object, transform_space="RELATIVE").o.geometry
        return g.GetNamedGrid.float(volume=volume, name=channel.name, remove=False).o.grid

    def replace(self, name, socket, shader):
        entry = self.obj.bundle[name]
        self.node_tree.links.new(socket, entry._input)
        if shader is not None:
            entry.shader.apply(shader)
        return entry

    def _commit_imports(self):
        from ..blender_state.import_pipeline import bind_pending_imports

        # A user may have deleted or copied a node within the block. Only
        # submit the actual nodes queued here, never a lookalike with its ID.
        bind_pending_imports(self.dataset, {
            node: self._pending[node] for node in self.obj.import_nodes if node in self._pending
        })

    def _new_import(self, source, name):
        from ..blender_state.import_pipeline import _reserved_slots, allocate_slot, check_units

        ds = self.dataset
        holder = ds.holder.object
        names = set(ds.sources)
        names.update(ch.name for ch in self._pending.values())
        name = unique_channel_name(name, names)
        # Retry an interrupted edit with the supplied model. No reader or
        # input configuration survives on the handle after the block.
        node = next((n for n in self.obj.import_nodes
                     if n.get("_MiN_unloaded") and "_MiN_bundle_socket" not in n
                     and n.label == name and n.inputs["original_path"].default_value == source.source
                     and n.inputs["channel_ix"].default_value == source.ix), None)
        if node is None:
            slot = allocate_slot(source, _reserved_slots(ds))
        else:
            slot = int(node["_MiN_source_id"].removeprefix("ch_id"))
        check_units(ds, source)
        local = SourceImport(data=source, name=name, slot=slot, products={"grid": ChannelImportModel()})
        if node is None:
            node = self.obj.create_import(local)
            node.inputs["Holder"].default_value = holder
            node.inputs["original_path"].default_value = source.source
            node.inputs["channel_ix"].default_value = source.ix
        self._pending[node] = local
        return node

    def import_grid(self, source: SourceModel | ImportedSource, *, name: str | None = None) -> ImportMicroscopyVolume:
        if isinstance(source, SourceModel):
            label = source.name if name is None else validate_channel_name(name)
            local = self.dataset.sources.get(label)
            if local is None or not local.matches(source):
                for node in self.obj.import_nodes:
                    ch = self._pending.get(node)
                    if ch is None:
                        continue
                    if ch.data is source or (ch.name, ch.data.source, ch.data.ix) == (label, source.source, source.ix):
                        return _wrap_import(node)
                return _wrap_import(self._new_import(source, label))
        elif isinstance(source, ImportedSource):
            if name is not None or source.dataset._require_holder().object != self.dataset.holder.object:
                raise ValueError("Pass a SourceModel to rename or transfer a source")
            local = source
        else:
            raise TypeError("import_grid takes a SourceModel or ImportedSource")
        node = self.obj.import_node(local)
        if node is not None and "Grid" not in node.outputs:
            raise ValueError("A label mask has no volume grid to reuse")
        if node is None and local.import_nodes:
            original = next((n for n in local.import_nodes if "Grid" in n.outputs), None)
            if original is None:
                raise ValueError("A label mask has no volume grid to reuse")
            node = self.obj.create_import(local)
            # Volume and surface use the same grid. Reuse its live VDB path
            # or RAM offset without opening the source or allocating a buffer.
            for socket in original.inputs:
                if socket.name != "Include" and hasattr(socket, "default_value") and not socket.is_linked:
                    target = node.inputs[socket.name]
                    target.default_value = socket.default_value
                    target.hide = socket.hide
            affine = geometry.import_affine(original)
            if affine:
                for target, value in zip(geometry.import_affine(node).inputs, affine.inputs):
                    target.default_value = value.default_value
            node.pop("_MiN_unloaded", None)
        if node is None or node.get("_MiN_unloaded"):
            raise ValueError("This source is no longer bound. Pass a SourceModel to import it again.")
        return _wrap_import(node)


@contextmanager
def _edit_representation(obj):
    """Activate the existing tree without clearing, arranging or splitting inputs."""
    from ..blender_state.import_pipeline import _preserve_selection

    if obj._session is not None:
        raise RuntimeError("This representation is already being edited")
    with _preserve_selection(bpy.context):
        if not obj.exists:
            obj.init_obj()
        if not obj.object.data.materials or not obj.object.data.materials[0]:
            obj.add_material()
        session = _EditSession(obj)
        obj._session = session
        try:
            with TreeBuilder.geometry(session.node_tree, arrange=None, clear=False, split_inputs=False):
                yield obj
            session._commit_imports()
        finally:
            session._pending.clear()
            obj._session = None
