"""Scoped edits to a live representation. No persistent Python graph or registry."""
from collections.abc import Callable
from contextlib import contextmanager

import bpy
from nodebpy import TreeBuilder, geometry as g
from nodebpy.builder import FloatSocketGrid

from ..blender_state.sources import graph_key
from ..importing.preparation import SourceImport
from ..models import SourceModel
from ..models.names import unique_channel_name, validate_channel_name
from ..models.types import CacheOption, FilePath, Resolution
from ..nodes.geometry.utilities._import_access import is_bound
from ..handle_blender_structs.node_handling import get_min_gn
from .channels import VolumeChannel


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
        self._slots: set[int] | None = None
        self._pending: dict[bpy.types.Node, SourceImport] = {}
        self._initializers: dict[bpy.types.Node, Callable[[SourceImport], None]] = {}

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
        entry = self.obj.channels[name]
        if entry._input.type != socket.type:
            argument = "grid" if isinstance(entry, VolumeChannel) else "mesh"
            raise TypeError(f"Use {argument}= to replace this channel without changing its type")
        self.node_tree.links.new(socket, entry._input)
        if shader is not None:
            entry.shader.apply(shader)
        return entry

    def _commit_imports(self):
        from ..blender_state.import_pipeline import bind_pending_imports

        # A user may have deleted or copied a node within the block. Only
        # submit the actual nodes queued here, never a lookalike with its ID.
        live = set(self.obj._import_nodes())
        pending = {n: item for n, item in self._pending.items() if n in live}
        bind_pending_imports(self.dataset, pending)
        for node, initialize in self._initializers.items():
            if node in pending:
                initialize(pending[node])
        if self._initializers:
            self.obj.sort_channel_inputs()

    def queue_import(self, source: SourceModel, name: str | None, resolution: Resolution | None,
                     cache_option: CacheOption | None, cache_path: FilePath | None, *, mesh_resolution=None):
        from ..blender_state.import_pipeline import _reserved_slots, allocate_slot, check_units, retry_import

        ds = self.dataset
        holder = ds.holder.object
        from ..blender_state.node_updates import validate_storage

        mesh = mesh_resolution is not None
        option = holder.get("_MiN_cache_option", "IN_RAM") if cache_option is None else cache_option
        if mesh and option == "IN_RAM":
            if cache_option is not None:
                raise ValueError("Label meshes require file storage")
            option = "TEMPORARY"
        if cache_path is None and option == "PATH":
            cache_path = holder.get("_MiN_cache_path", "")
        root = validate_storage(option, cache_path)
        in_ram = option == "IN_RAM"
        if resolution == "dynamic" and not in_ram:
            raise ValueError("Dynamic resolution requires IN_RAM storage")
        names = {n.label for n in self.obj._import_nodes() if is_bound(n)}
        names.update(ch.name for ch in self._pending.values())
        label = source.name if name is None else validate_channel_name(name)
        name = unique_channel_name(label, names)
        # Retry an interrupted edit with the supplied model. No reader or
        # input configuration survives on the handle after the block.
        node = retry_import(self.obj, self._pending, source, name, mesh=mesh)
        if node is None:
            if self._slots is None:
                self._slots = _reserved_slots(ds)
            slot = allocate_slot(source, self._slots)
        else:
            slot = int(graph_key(node).removeprefix("ch_id"))
        check_units(ds, source)
        local = SourceImport.plan(source, name=name, slot=slot, cache_option=option, cache_root=root,
                                  grid=not mesh, mesh_resolution=mesh_resolution)
        if node is None:
            node = self.obj._create_import(local, mesh=mesh)
            node.inputs["Holder"].default_value = holder
            node.inputs["original_path"].default_value = source.source
            node.inputs["channel_ix"].default_value = source.ix
        if not mesh:
            dynamic = in_ram and resolution in (None, "dynamic")
            node.inputs["Scale Mode"].default_value = "Multiscale" if dynamic else "Static Scale"
        self._pending[node] = local
        return node


@contextmanager
def _edit_representation(obj):
    """Activate the existing tree without clearing, arranging or splitting inputs."""
    from ..blender_state.import_pipeline import _preserve_selection

    if obj._session is not None:
        raise RuntimeError("This representation is already being edited")
    with _preserve_selection(bpy.context):
        if not obj.exists:
            obj._init_obj()
        if not obj.object.data.materials or not obj.object.data.materials[0]:
            obj._add_material()
        session = _EditSession(obj)
        obj._session = session
        try:
            with TreeBuilder.geometry(session.node_tree, arrange=None, clear=False, split_inputs=False):
                yield obj
            session._commit_imports()
        finally:
            session._pending.clear()
            session._initializers.clear()
            obj._session = None
