"""Scoped edits to a live representation. No persistent Python graph or registry."""
from contextlib import contextmanager

import bpy
from nodebpy import TreeBuilder, geometry as g
from nodebpy.builder import FloatSocketGrid, GeometrySocket

from ..blender_state.sources import ImportedSource
from ..data_model import DatasetModel, SourceModel, unique_channel_name, validate_channel_name
from ..nodes.geometry import ImportMicroscopyVolume
from ..handle_blender_structs.min_keys import min_keys
from ..handle_blender_structs.node_handling import get_min_gn
from .channels import VolumeChannel
from .styles import MeshShader, VolumeShader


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

    def __init__(self, obj):
        self.dataset = obj.dataset
        self.obj = obj
        self.node_tree = obj.node_tree
        self._pending: dict[str, SourceModel] = {}

    def read_grid(self, channel: VolumeChannel) -> FloatSocketGrid:
        if not isinstance(channel, VolumeChannel):
            raise TypeError("Expected a published volume channel")
        source = channel._representation
        if source.node_tree == self.node_tree:
            return channel.grid
        if _depends_on(source.node_tree, self.node_tree, set()):
            raise ValueError("Reading this grid would create an object dependency cycle")
        volume = g.ObjectInfo(object=source.object, transform_space="RELATIVE").o.geometry
        return g.GetNamedGrid.float(volume=volume, name=channel.name, remove=False).o.grid

    def _validate(self, value, shader):
        volume = self.obj.min_type == min_keys.VOLUME
        expected = FloatSocketGrid if volume else GeometrySocket
        if not isinstance(value, expected):
            raise TypeError(f"Expected a nodebpy {expected.__name__}")
        if shader is not None and not isinstance(shader, VolumeShader if volume else MeshShader):
            raise TypeError("Shader settings must match the representation")
        socket = value.socket
        if socket.id_data != self.node_tree or not socket.is_output:
            raise ValueError("Use an output in this tree, or read_grid for a different object")
        # A value derived from this bundle's own output would feed back into it.
        upstream = [socket.node]
        seen = set()
        while upstream:
            node = upstream.pop()
            if node in seen:
                continue
            if node == self.node_tree.nodes["Channel Bundle"]:
                raise ValueError("Publishing this socket would create a bundle cycle")
            seen.add(node)
            upstream.extend(link.from_node for inp in node.inputs for link in inp.links)
        return socket

    def add(self, name, value, source, shader):
        socket = self._validate(value, shader)
        if not name or not name.strip():
            raise ValueError("A channel needs a name")
        name = unique_channel_name(validate_channel_name(name), self.obj.bundle)
        if source is not None and not isinstance(source, (SourceModel, ImportedSource)):
            raise TypeError("Expected a SourceModel or ImportedSource")
        local = None
        if isinstance(source, ImportedSource):
            if source.dataset.holder.object != self.dataset.holder.object:
                raise ValueError("Source belongs to another dataset")
            local = source
            source = None
        elif source is not None:
            local = self._find_source(source, source.name)
        entry = self.obj.publish_output(name, socket, source)
        if local is not None:
            entry._branch[2]["_MiN_import_id"] = local.identifier
        if shader is not None:
            entry.shader.apply(shader)
        return entry

    def replace(self, name, value, shader):
        socket = self._validate(value, shader)
        entry = self.obj.bundle[name]
        target = entry._input
        self.node_tree.links.new(socket, target)
        if shader is not None:
            entry.shader.apply(shader)
        return entry

    def _commit_imports(self):
        from ..blender_state.import_pipeline import build_request, prepare_data
        from ..blender_state import streams

        ds = self.dataset
        holder = ds.holder.object
        # Only prepare imports still present when the editor closes.
        pending = {node["_MiN_source_id"]: node for node in self.obj.import_nodes
                   if node.get("_MiN_source_id") in self._pending}
        if not pending:
            # Even an edit without new sources can delete or exclude an import.
            if streams.stream_for_holder(holder) is not None:
                streams._refresh_scene(ds.scene.scene)
            return

        channels = []
        for key in pending:
            source = self._pending[key]
            viz = source.viz.model_copy(update={
                "volume": self.obj.min_type == min_keys.VOLUME,
                "surface": self.obj.min_type == min_keys.SURFACE,
                "labelmask": False,
            })
            channels.append(source.model_copy(update={"viz": viz}))
        model = DatasetModel(channels=channels, name=holder.name, cache_option=holder["_MiN_cache_option"],
                             cache_path=holder["_MiN_cache_path"], dynamic_scale=holder["_MiN_scale"] == "DYNAMIC")
        request = build_request(model, holder=holder, append=True)
        job = prepare_data(request, pending_imports=set(pending.values()))
        try:
            ds._place_imports(job.model)
            origin = -ds.holder.dataset_intermediate_bbox[0]
            for ch in job.model.channels:
                self.obj.update_ch_data(ch, origin, preserve_include=True)
            if job.stream:
                ds.holder.enable_packed_volume_data(True)
                job.stream.holder = holder
                job.stream.dataset_origin = origin
                job.stream.store_volume_data()
                job.stream.attach(ds)
                job.stream = None
        finally:
            job.close()

    def _find_source(self, source, name):
        existing = self.dataset.sources.get(name)
        if existing and existing.matches(source):
            return existing
        return next((ch for ch in self._pending.values()
                     if ch.data is source.data or (ch.name == name and ch.data.source == source.data.source
                                                  and ch.data.ix == source.data.ix)), None)

    def _new_import(self, source, name):
        from ..blender_state.import_pipeline import _reserved_slots, new_source_input

        ds = self.dataset
        holder = ds.holder.object
        names = set(ds.sources)
        names.update(ch.name for ch in self._pending.values())
        name = unique_channel_name(name, names)
        # Retry an interrupted edit with the supplied model. No reader or
        # input configuration survives on the handle after the block.
        node = next((n for n in self.obj.import_nodes
                     if n.get("_MiN_unloaded") and "_MiN_bundle_socket" not in n
                     and n.label == name and n.inputs["original_path"].default_value == source.data.source
                     and n.inputs["channel_ix"].default_value == source.data.ix), None)
        if node is None:
            used = _reserved_slots(ds)
            slot = source.data.ix if source.data.ix not in used else max(used) + 1
        else:
            slot = int(node["_MiN_source_id"].removeprefix("ch_id"))
        local = new_source_input(ds, source, name, slot=slot)
        if node is None:
            node = self.obj.create_import(local)
            node.inputs["Holder"].default_value = holder
            node.inputs["original_path"].default_value = source.data.source
            node.inputs["channel_ix"].default_value = source.data.ix
        self._pending[local.identifier] = local
        return node

    def import_grid(self, source: SourceModel | ImportedSource, *, name: str | None = None) -> ImportMicroscopyVolume:
        if isinstance(source, SourceModel):
            label = source.name if name is None else validate_channel_name(name)
            local = self._find_source(source, label)
            if local is None:
                return _wrap_import(self._new_import(source, label))
        elif isinstance(source, ImportedSource):
            if name is not None or source.dataset.holder.object != self.dataset.holder.object:
                raise ValueError("Pass a SourceModel to rename or transfer a source")
            local = source
        else:
            raise TypeError("import_grid takes a SourceModel or ImportedSource")
        node = self.obj.import_node(local)
        if node is None and isinstance(local, SourceModel):
            return _wrap_import(self._new_import(local, local.name))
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
            key = "channel_affine_" + local.identifier
            affine = original.id_data.nodes.get(key)
            if affine:
                for target, value in zip(self.node_tree.nodes[key].inputs, affine.inputs):
                    target.default_value = value.default_value
            node.pop("_MiN_unloaded", None)
        if node is None or (node.get("_MiN_unloaded") and local.identifier not in self._pending):
            raise ValueError("This source is no longer bound. Pass a SourceModel to import it again.")
        return _wrap_import(node)


class _GridImport:
    def import_grid(self, source: SourceModel | ImportedSource, *, name: str | None = None) -> ImportMicroscopyVolume:
        """Bind a source or reuse its existing Import Microscopy Volume instance."""
        return self._editing.import_grid(source, name=name)


@contextmanager
def _edit_representation(obj):
    """Activate the existing tree without clearing, arranging or splitting inputs."""
    from ..blender_state.import_pipeline import _preserve_selection

    if obj._session is not None:
        raise RuntimeError("This representation is already being edited")
    with _preserve_selection(bpy.context):
        if not obj.exists:
            obj.dataset._create_representation(obj.min_type)
        if not obj.object.data.materials or not obj.object.data.materials[0]:
            obj.add_material(None)
        session = _EditSession(obj)
        obj._session = session
        try:
            with TreeBuilder.geometry(session.node_tree, arrange=None, clear=False, split_inputs=False):
                yield obj
            session._commit_imports()
        finally:
            session._pending.clear()
            obj._session = None
