"""Scoped edits to a live representation. No persistent Python graph or registry."""
from contextlib import contextmanager
from uuid import uuid4

import bpy
from nodebpy import TreeBuilder, geometry as g
from nodebpy.builder import FloatSocketGrid, GeometrySocket

from ..data_model import SourceModel, ChannelVizModel, validate_channel_name
from ..nodes.geometry import ImportMicroscopyVolume
from ..handle_blender_structs.min_keys import min_keys
from ..handle_blender_structs.node_handling import get_min_gn
from .colormap import set_color_ramp_from_ch
from .channels import VolumeChannel
from .styles import MeshShader, Output, VolumeShader, apply_style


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
        self._pending = set()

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
        validate_channel_name(name)
        if name in self.obj.bundle:
            raise ValueError(f"Channel {name!r} already exists")
        if source is not None and not isinstance(source, SourceModel):
            raise TypeError("Expected a SourceModel for source defaults")
        local = self.dataset.sources.get(source.name) if source is not None else None
        if local is not None and (local.data.source, local.data.ix) == (source.data.source, source.data.ix):
            source = local
        else:
            local = None
        slot = len(self.obj.bundle)
        viz = source.viz if source else ChannelVizModel(ix=slot, name=name)
        metadata = {"threshold": 0.0, "max": 1}
        if source is not None:
            metadata.update(source.import_for(self.obj.min_type).metadata)
        output = Output(name, "out_" + uuid4().hex[:12], slot, viz, metadata)
        mat = self.obj.add_material(output)
        add = mat.node_tree.nodes["Add Shaders"]
        self.obj.shader_count = len(add.inputs)
        output.slot = next((i for i, inp in enumerate(add.inputs) if not inp.is_linked), 0)
        entry = self.obj.publish(output, socket)
        set_color_ramp_from_ch(output, mat.node_tree.nodes[f"[color_lut_{output.identifier}]"])
        if local is not None:
            entry._branch[2]["_MiN_import_id"] = local.identifier
        apply_style(entry, shader)
        return entry

    def replace(self, name, value, shader):
        socket = self._validate(value, shader)
        entry = self.obj.bundle[name]
        target = entry._input
        self.node_tree.links.new(socket, target)
        apply_style(entry, shader)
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

        model = ds.model
        ram = model.cache_option == "IN_RAM"
        previous = streams.stream_for_holder(holder) if ram else None
        active = {c.channel.identifier: c.channel for c in previous.channels} if previous else {}
        channels = []
        for source in model.channels:
            key = source.identifier
            if not ram and key not in pending:
                continue
            old = active.get(key)
            viz = source.viz.model_copy(update={
                "volume": bool(old and old.viz.volume),
                "surface": bool(old and old.viz.surface),
                "labelmask": False,
            })
            if key in pending:
                setattr(viz, self.obj.min_type.name.lower(), True)
            ch = source.model_copy(update={"viz": viz})
            if old:
                # The volume and surface representations share the same packed grid.
                artifact = old.generated.volume if old.viz.volume else old.generated.surface
                ch.generated = old.generated.model_copy(update={"volume": artifact, "surface": artifact})
            channels.append(ch)
        request = build_request(model.model_copy(update={"channels": channels}), holder=holder)
        job = prepare_data(request, pending_imports=set(pending.values()))
        try:
            for ch in job.model.channels:
                if ch.identifier in pending:
                    self.obj.update_ch_data(ch, model.dataset_origin_world, preserve_include=True)
                    ds.sources[ch.name].generated = ch.generated
            if job.stream:
                ds.holder.enable_packed_volume_data(True)
                job.stream.store_volume_data()
                job.stream.attach(ds)
                job.stream = None
        finally:
            job.close()

    def import_grid(self, source: SourceModel, *, name: str | None = None) -> ImportMicroscopyVolume:
        if not isinstance(source, SourceModel):
            raise TypeError("import_grid takes a SourceModel")
        if self.dataset.model is None and self.dataset.holder.DATASET_INPUT_SCALE in self.dataset.holder.object:
            # An attached handle can reuse a live binding without any reader.
            matches = [node for node in self.obj.import_nodes
                       if not node.get("_MiN_unloaded")
                       and "original_path" in node.inputs and "channel_ix" in node.inputs
                       and node.inputs["original_path"].default_value == source.data.source
                       and node.inputs["channel_ix"].default_value == source.data.ix]
            if len(matches) == 1:
                return _wrap_import(matches[0])
            raise ValueError("A new or ambiguous source needs the original import configuration")
        local = self.dataset.add_source(source, name=name)
        node = self.obj.import_node(local)
        if node is None:
            node = self.obj.create_import(local)
            node.inputs["Holder"].default_value = self.dataset.holder.object
            # Until preparation succeeds, a later edit can retry this same node.
            node["_MiN_unloaded"] = True
        if node.get("_MiN_unloaded"):
            self._pending.add(local.identifier)
        return _wrap_import(node)


class _GridImport:
    def import_grid(self, source: SourceModel, *, name: str | None = None) -> ImportMicroscopyVolume:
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
            obj._session = None
