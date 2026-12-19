"""Scoped edits to a live representation. No persistent Python graph or registry."""
from contextlib import ExitStack, contextmanager
from uuid import uuid4

import bpy
from nodebpy import TreeBuilder, geometry as g
from nodebpy.builder import FloatSocketGrid, GeometrySocket

from ..data_model import ChannelModel, ChannelVizModel, validate_channel_name
from ..geometry import ImportMicroscopyVolume
from ..handle_blender_structs.min_keys import min_keys
from ..handle_blender_structs.node_handling import get_min_gn
from ..min_nodes.shader_nodes import set_color_ramp_from_ch
from .channels import MeshChannel, VolumeChannel
from .styles import MeshShader, Output, VolumeShader, apply_style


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


def _restore_link(tree, target, original, muted):
    for link in list(target.links):
        tree.links.remove(link)
    if original is not None:
        tree.links.new(original, target).is_muted = muted


def _remove_new_nodes(tree, previous):
    for node in list(tree.nodes):
        if node.as_pointer() not in previous:
            tree.nodes.remove(node)


class GeometryEdit:
    def __init__(self, dataset, obj, undo):
        self.dataset = dataset
        self.obj = obj
        self.node_tree = obj.node_tree
        self._undo = undo
        self._pending = {}
        self._original_model = dataset.model
        self._active = True

    @property
    def bundle(self):
        return self.obj.bundle

    def _check(self):
        if not self._active:
            raise RuntimeError("The geometry edit has ended")

    def read_grid(self, channel: VolumeChannel) -> FloatSocketGrid:
        self._check()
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
        self._check()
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

    def _add(self, name, value, source, shader):
        socket = self._validate(value, shader)
        if not name or not name.strip():
            raise ValueError("A channel needs a name")
        validate_channel_name(name)
        if name in self.bundle:
            raise ValueError(f"Channel {name!r} already exists")
        if source is not None and not isinstance(source, ChannelModel):
            raise TypeError("Expected a ChannelModel for source defaults")
        local = self.dataset.channels.get(source.name) if source is not None else None
        if local is not None and (local.data.source, local.data.ix) == (source.data.source, source.data.ix):
            source = local
        else:
            local = None
        slot = len(self.bundle)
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
        apply_style(entry, shader, self._undo)
        return entry

    def _replace(self, name, value, shader):
        socket = self._validate(value, shader)
        entry = self.bundle[name]
        target = entry._input
        link = target.links[0] if target.is_linked else None
        self._undo.callback(_restore_link, self.node_tree, target,
                            link.from_socket if link else None, bool(link and link.is_muted))
        self.node_tree.links.new(socket, target)
        apply_style(entry, shader, self._undo)
        return entry

    def _commit_imports(self):
        if not self._pending:
            return
        from ..blender_state.import_pipeline import build_request, prepare_data
        from ..blender_state.streams import stream_for_holder

        ds = self.dataset
        model = ds.model
        ram = model.cache_option == "IN_RAM"
        holder = ds.holder.object
        previous = stream_for_holder(holder) if ram else None
        active = {c.channel.identifier: c.channel for c in previous.channels} if previous else {}
        channels = []
        for source in model.channels:
            key = source.identifier
            if not ram and key not in self._pending:
                continue
            old = active.get(key)
            viz = source.viz.model_copy(update={
                "volume": bool(old and old.viz.volume),
                "surface": bool(old and old.viz.surface),
                "labelmask": False,
            })
            if key in self._pending:
                setattr(viz, self.obj.min_type.name.lower(), True)
            ch = source.model_copy(update={"viz": viz})
            if old:
                # The volume and surface representations share the same packed grid.
                artifact = old.generated.volume if old.viz.volume else old.generated.surface
                ch.generated = old.generated.model_copy(update={"volume": artifact, "surface": artifact})
            channels.append(ch)
        request = build_request(model.model_copy(update={"channels": channels}), holder=holder)
        job = prepare_data(request, reuse_stream=previous is not None)
        try:
            if model is not self._original_model:
                ds._place_sources(model)
            for ch in job.model.channels:
                if ch.identifier in self._pending:
                    self.obj.update_ch_data(ch, model.dataset_origin_world)
                    ds.channels[ch.name].generated = ch.generated
            if job.stream:
                ds.holder.enable_packed_volume_data(True)
                job.stream.store_volume_data()
                job.stream.attach(ds)
                job.stream = None
        finally:
            job.close()


class GridImport:
    def import_grid(self, source: ChannelModel, *, name: str | None = None) -> ImportMicroscopyVolume:
        self._check()
        if not isinstance(source, ChannelModel):
            raise TypeError("import_grid takes a ChannelModel")
        if self.dataset.model is None and self.dataset.holder.DATASET_INPUT_SCALE in self.dataset.holder.object:
            # An attached handle can reuse a live binding without any reader.
            matches = [node for node in self.obj.import_nodes
                       if not node.get("_MiN_unloaded") and "Grid" in node.outputs
                       and node.inputs["original_path"].default_value == source.data.source
                       and node.inputs["channel_ix"].default_value == source.data.ix]
            if len(matches) == 1:
                return ImportMicroscopyVolume(matches[0])
            raise ValueError("A new or ambiguous source needs the original import configuration")
        model, local = self.dataset._source_model(source, name)
        self.dataset.model = model
        node = self.obj.import_node(local)
        if node is None:
            node = self.obj.create_import(local)
            node.inputs["Holder"].default_value = self.dataset.holder.object
            self._pending[local.identifier] = node
        return ImportMicroscopyVolume(node)


class VolumeEdit(GridImport, GeometryEdit):
    def add_channel(self, name: str, *, grid: FloatSocketGrid, source: ChannelModel | None = None,
                    shader: VolumeShader | None = None) -> VolumeChannel:
        return self._add(name, grid, source, shader)

    def replace_channel(self, name: str, *, grid: FloatSocketGrid,
                        shader: VolumeShader | None = None) -> VolumeChannel:
        return self._replace(name, grid, shader)


class MeshEdit(GeometryEdit):
    def add_channel(self, name: str, *, mesh: GeometrySocket, source: ChannelModel | None = None,
                    shader: MeshShader | None = None) -> MeshChannel:
        return self._add(name, mesh, source, shader)

    def replace_channel(self, name: str, *, mesh: GeometrySocket,
                        shader: MeshShader | None = None) -> MeshChannel:
        return self._replace(name, mesh, shader)


class SurfaceEdit(GridImport, MeshEdit):
    pass


@contextmanager
def edit_representation(dataset, kind):
    """Use the existing tree without clearing, arranging or splitting group inputs."""
    from ..blender_state.import_pipeline import _preserve_selection

    editors = {min_keys.VOLUME: VolumeEdit, min_keys.SURFACE: SurfaceEdit, min_keys.LABELMASK: MeshEdit}
    with _preserve_selection(bpy.context), ExitStack() as undo:
        new = dataset._child(kind) is None
        obj = dataset._ensure_representation(kind)
        tree = obj.node_tree
        if new:
            data = obj.object.data
            collection = bpy.data.volumes if obj.object.type == "VOLUME" else bpy.data.meshes
            undo.callback(collection.remove, data)
            undo.callback(bpy.data.node_groups.remove, tree)
            undo.callback(bpy.data.objects.remove, obj.object, do_unlink=True)
        undo.callback(setattr, dataset, "model", dataset.model)
        bundle = tree.nodes["Channel Bundle"]
        count = len(bundle.bundle_items)

        def rollback_bundle():
            while len(bundle.bundle_items) > count:
                bundle.bundle_items.remove(bundle.bundle_items[-1])

        undo.callback(rollback_bundle)
        undo.callback(_remove_new_nodes, tree, {node.as_pointer() for node in tree.nodes})
        if obj.object.data.materials and obj.object.data.materials[0]:
            shader = obj.material.node_tree
            add = shader.nodes.get("Add Shaders")
            if add:
                undo.callback(setattr, add, "node_tree", add.node_tree)
            undo.callback(_remove_new_nodes, shader, {node.as_pointer() for node in shader.nodes})
        else:
            material = obj.add_material(None)
            undo.callback(bpy.data.materials.remove, material, do_unlink=True)
        editor = editors[kind](dataset, obj, undo)
        obj._edit_undo = undo
        try:
            with TreeBuilder.geometry(tree, arrange=None, clear=False, split_inputs=False):
                yield editor
            editor._commit_imports()
            undo.pop_all()
        finally:
            editor._active = False
            obj._edit_undo = None
