"""Integration checks for live, scoped Geometry Nodes edits."""
import bpy
import pytest
from nodebpy import geometry as g

import microscopynodes as micn
from microscopynodes.nodes import geometry as mg
from microscopynodes.blender_state import streams
from .test_dataset_state import sources


@pytest.mark.parametrize("storage", ["PATH", "IN_RAM"])
def test_empty_and_mask(sources, storage):
    with micn.Dataset("Overlay", cache_option=storage, cache_path=sources[0].parent).volume() as volume:
        ds = volume.dataset
        assert ds.volume.exists and not ds.surface.exists and not ds.labelmask.exists
        assert "_MiN_dataset_intermediate_bbox" not in ds.holder.object
        assert volume.node_tree == ds.volume.node_tree
        source = micn.SourceModel.from_file(sources[0], name="DNA")
        dna = volume.import_grid(source)
        assert ds.volume.sources["DNA"].node == dna.node and dna.node.get("_MiN_unloaded")
        assert volume.sources["DNA"].node == dna.node
        with pytest.raises(ValueError, match="Finish the import"):
            dna.update_source(source)
        signal = volume.import_grid(micn.SourceModel.from_file(sources[1], name="Signal"))
        mask = mg.MaskGrid(grid=signal.o.grid, with_="Grid", mask=dna.o.grid, holder=ds.holder.object)
        a = volume.add_channel("Inside", grid=mask.o.inside_mask,
                               shader=micn.VolumeShader(colormap="inferno", contrast_limits=(0.1, 0.9)))
        b = volume.add_channel("Outside", grid=mask.o.outside_mask)
    assert a.shader_slot == 0 and b.shader_slot == 1
    assert a.import_node is None and b.import_node is None
    a.visible = False
    assert not a.visible and b.visible and signal.node.inputs["Include"].default_value
    assert dna.node.inputs["original_path"].default_value == str(sources[0])
    assert len(ds.volume.sources) == 2
    assert ds.holder.object.name == "Overlay"
    assert ds.slicecube.object.scale.x > 0
    if storage == "IN_RAM":
        stream = streams.stream_for_holder(ds.holder.object)
        assert len(stream.channels) == 2 and all(c.enabled for c in stream.channels)
        bpy.context.scene.frame_set(1)
        assert all(c.key[0] == 1 for c in stream.channels)
    attached = micn.Dataset.from_holder(ds.holder.object)
    with attached.volume.edit() as again:
        assert again.node_tree == volume.node_tree
        replaced = again.replace_channel("Inside", grid=b.grid)
        assert replaced.identifier == a.identifier
        assert not replaced.visible and replaced.shader_slot == 0
    assert a.grid.socket == b.grid.socket


@pytest.mark.parametrize("storage", ["PATH", "IN_RAM"])
def test_editor_binds_only_queued_nodes_in_one_job(sources, storage, monkeypatch):
    from microscopynodes.blender_state import import_pipeline
    from microscopynodes.blender_state.in_memory import StreamingDataset

    ds = micn.Dataset(cache_option=storage, cache_path=sources[0].parent)
    jobs, attachments = [], []
    apply = import_pipeline.apply_import
    attach = StreamingDataset.attach

    def track_apply(job, **kwargs):
        jobs.append(job)
        return apply(job, **kwargs)

    def track_attach(stream, dataset):
        attachments.append(dataset)
        return attach(stream, dataset)

    monkeypatch.setattr(import_pipeline, "apply_import", track_apply)
    monkeypatch.setattr(StreamingDataset, "attach", track_attach)
    with ds.volume("Custom") as volume:
        dna = micn.SourceModel.from_file(sources[0], name="DNA")
        first = volume.import_grid(dna).node
        second = volume.import_grid(sources[1], name="Signal").node
        second.inputs["Include"].default_value = False
        # A copied instance with the old name and ID must not take over a pending binding.
        first.name = "Renamed during editing"
        copy = volume.node_tree.nodes.new("GeometryNodeGroup")
        copy.node_tree = first.node_tree
        copy.name = "IMPORT_ch_id0"
        copy["_MiN_source_id"] = first["_MiN_source_id"]
        copy["_MiN_unloaded"] = True
        copy.label = "Untouched"
        assert volume.sources["DNA"].node == first
    job, = jobs
    assert job.closed and job.stream is None
    assert job.request.targets == (first, second)
    assert attachments == ([ds] if storage == "IN_RAM" else [])
    assert copy.get("_MiN_unloaded") and copy.label == "Untouched"
    assert volume.sources["DNA"].node == first
    assert volume.sources["Signal"].node == second
    assert volume.sources["Untouched"].node == copy
    assert not second.inputs["Include"].default_value
    assert not volume.channels and not ds.volume.exists
    with ds.mesh("Custom mesh") as mesh:
        with pytest.raises(TypeError):
            mesh.import_grid(volume.sources["Signal"])
    assert len(jobs) == 1 and not mesh.sources


def test_changed_target_cancels_staged_editor_read(sources, monkeypatch):
    from microscopynodes.blender_state import import_pipeline

    ds = micn.open(sources[0])
    holder = ds.holder.object
    previous = streams.stream_for_holder(holder)
    original = list(ds.volume.sources)
    apply = import_pipeline.apply_import
    jobs = []

    def remove_target(job, **kwargs):
        jobs.append(job)
        node, = job.request.targets
        node.id_data.nodes.remove(node)
        return apply(job, **kwargs)

    monkeypatch.setattr(import_pipeline, "apply_import", remove_target)
    with pytest.raises(ValueError, match="target import node"):
        with ds.volume() as volume:
            volume.import_grid(sources[1], name="Interrupted")
    job, = jobs
    assert job.closed and job.stream.registration not in streams.pool.limits
    assert streams.stream_for_holder(holder) is previous
    assert list(ds.volume.sources) == original


def test_lazy_projection(sources):
    ds = micn.Dataset()
    handle = ds.volume
    assert not handle.exists and not streams.stream_for_holder(ds.holder.object)
    source = micn.SourceModel.from_file(sources[0])
    with ds.volume() as volume:
        imported = volume.import_grid(source)
        result = volume.add_channel("Source", grid=imported.o.grid)
    assert handle.exists and handle.channels["Source"].included
    with ds.surface() as surface:
        grid = surface.read_grid(result)
        mesh = g.GridToMesh(grid=grid, threshold=0.25).o.mesh
        projected = mg.ProjectGridToMesh(grid=grid, mesh=mesh, holder=ds.holder.object, name="mean")
        output = surface.add_channel("Projection", mesh=projected.o.mesh, shader=micn.MeshShader(attribute="mean"))
    assert output.mesh.socket.node == projected.node
    assert output.shader_slot == 0
    evaluated = ds.surface.object.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh_data = evaluated.to_mesh()
    try:
        assert len(mesh_data.vertices) > 0
        assert mesh_data.attributes["mean"].domain == "POINT"
    finally:
        evaluated.to_mesh_clear()
    assert grid.socket.node.inputs["Name"].default_value == "Source"
    with ds.labelmask() as labels:
        labels.add_channel("Other", mesh=g.Cube().o.mesh)
    assert ds.labelmask.channels["Other"].shader_slot == 0


def test_failed_edit_keeps_blender_changes_and_closes_editor(sources):
    ds = micn.open(sources[0])
    attached = micn.Dataset.from_holder(ds.holder.object)
    entry = next(iter(ds.volume.channels.values()))
    with pytest.raises(ValueError, match="needs a name"):
        with attached.volume() as volume:
            masked = mg.MaskGrid(grid=entry.grid, with_="Box", object=ds.slicecube.object,
                                 holder=ds.holder.object)
            volume.channels[entry.name].visible = False
            volume.replace_channel(entry.name, grid=masked.o.inside_mask)
            volume.add_channel("Copy", grid=entry.grid)
            assert volume.add_channel("Copy", grid=entry.grid).name == "Copy_001"
            assert volume.add_channel("Copy_001", grid=entry.grid).name == "Copy_002"
            volume.add_channel("", grid=entry.grid)
    assert entry.grid.socket == masked.o.inside_mask.socket and not entry.visible
    assert ds.volume.channels["Copy"].grid.socket == entry.grid.socket
    with pytest.raises(RuntimeError, match="with ds.volume"):
        volume.replace_channel(entry.name, grid=entry.grid)
    with pytest.raises(ValueError, match="this tree"):
        with micn.Dataset().volume() as other:
            other.add_channel("Invalid", grid=entry.grid)
    assert other.dataset.volume.exists and not other.dataset.volume.channels


def test_live_ram_imports(sources):
    model = micn.DatasetModel.from_file(sources[0])
    ds = micn.load(model)
    obj = ds.volume
    tree = obj.node_tree
    node = next(iter(obj.sources.values())).node
    stream = streams.stream_for_holder(ds.holder.object)
    channel, = stream.channels
    node.inputs["Include"].default_value = False
    stream.sync_imports()
    assert not channel.enabled
    # Another instance, disconnected and manually renamed, still requests a read.
    extra = tree.nodes.new("GeometryNodeGroup")
    extra.name = "My copy"
    extra.node_tree = node.node_tree
    for key in ("Holder", "Source", "original_path", "channel_ix"):
        extra.inputs[key].default_value = node.inputs[key].default_value
    extra.inputs["Include"].default_value = True
    stream.sync_imports()
    assert channel.enabled and channel.nodes == [extra]
    tree.nodes.remove(extra)
    stream.sync_imports()
    assert not channel.enabled
    computed = tree.nodes.new("FunctionNodeInputBool")
    tree.links.new(computed.outputs[0], node.inputs["Include"])
    stream.sync_imports()
    assert channel.enabled
    ds.update(model, update_data=False)
    assert node.inputs["Include"].links[0].from_node == computed


def test_keyframed_include_and_slice_anchor(sources):
    model = micn.DatasetModel.from_file(sources[0])
    ds = micn.load(model)
    entry = next(iter(ds.volume.channels.values()))
    node = entry.import_node.node
    include = node.inputs["Include"]
    include.default_value = False
    include.keyframe_insert("default_value", frame=0)
    include.default_value = True
    include.keyframe_insert("default_value", frame=1)
    stream = streams.stream_for_holder(ds.holder.object)
    tree = ds.volume.node_tree
    with ds.volume() as volume:
        clipped = mg.MaskGrid(grid=entry.grid, with_="Box", object=ds.slicecube.object, holder=ds.holder.object)
        volume.replace_channel(entry.name, grid=clipped.o.inside_mask)
    for mode in ("GEOMETRY", "SHADER"):
        bpy.context.scene.frame_set(0)
        model.slice_cube_mode = mode
        ds.update(model, update_data=False)
        assert not include.default_value
        stream.sync_imports()
        assert not stream.channels[0].enabled
        assert entry.grid.node == clipped.node
        anchor = tree.nodes["SLICE_OUTPUT_ch_id0"]
        expected = tree.nodes["SLICE_CUBE_ch_id0"] if mode == "GEOMETRY" else node
        assert anchor.inputs[0].links[0].from_node == expected
        bpy.context.scene.frame_set(1)
        assert stream.channels[0].enabled


def test_reopen_and_cycle(sources, tmp_path):
    ds = micn.open(sources[0], cache_option="PATH", cache_path=tmp_path)
    other = micn.Dataset("Other")
    with other.volume() as volume:
        derived = volume.add_channel("Read", grid=volume.read_grid(next(iter(ds.volume.channels.values()))))
    with pytest.raises(ValueError, match="cycle"):
        with ds.volume() as volume:
            volume.read_grid(derived)
    name = other.holder.object.name
    derived.visible = False
    path = str(tmp_path / "derived.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    attached = micn.Dataset.from_holder(bpy.data.objects[name])
    result = attached.volume.channels["Read"]
    assert result.shader_slot == 0 and not result.visible
    with attached.volume() as volume:
        volume.add_channel("Second", grid=result.grid)
    assert attached.volume.channels["Second"].shader_slot == 1


@pytest.mark.parametrize("storage", ["PATH", "IN_RAM"])
def test_independent_grid_imports(sources, storage):
    ds = micn.Dataset("Separate", cache_option=storage, cache_path=sources[0].parent)
    first = micn.SourceModel.from_file(sources[0], name="DNA")
    assert not ds.volume.exists and not streams.stream_for_holder(ds.holder.object)
    with ds.volume() as volume:
        dna = volume.import_grid(first)
        a = volume.add_channel("DNA", grid=dna.o.grid)
    assert a.import_node.node == dna.node and a.included
    with ds.surface() as surface:
        more = surface.import_grid(first)
        assert more.node != dna.node
        surface.add_channel("Shape", mesh=g.GridToMesh(grid=more.o.grid).o.mesh)
    with ds.volume() as volume:
        extra = volume.import_grid(micn.SourceModel.from_file(sources[1], name="Signal"))
        volume.add_channel("Signal", grid=extra.o.grid)
    assert ds.volume.sources["Signal"].node != ds.volume.sources["DNA"].node
    if storage == "IN_RAM":
        stream = streams.stream_for_holder(ds.holder.object)
        assert [len(c.nodes) for c in stream.channels] == [1, 1, 1]
        assert extra.node.inputs["Vertex Offset"].default_value > 0


def test_failed_preparation_keeps_graph_and_can_retry(sources, monkeypatch):
    from microscopynodes.blender_state import import_pipeline

    ds = micn.open(sources[0])
    original = next(iter(ds.volume.channels.values()))
    stream = streams.stream_for_holder(ds.holder.object)
    tree = ds.volume.node_tree
    note = tree.nodes.new("NodeFrame")
    note.label = "My notes"
    note.location = (500, 300)

    def fail(*args, **kwargs):
        raise RuntimeError("Unavailable source")

    prepare = import_pipeline.prepare_data
    monkeypatch.setattr(import_pipeline, "prepare_data", fail)
    source = micn.SourceModel.from_file(sources[1], name="New")
    with pytest.raises(RuntimeError, match="Unavailable source"):
        with ds.volume() as volume:
            new = volume.import_grid(source)
            volume.add_channel("Extra", grid=new.o.grid)
            volume.replace_channel(original.name, grid=new.o.grid)
    assert original.grid.node == new.node
    assert ds.volume.channels["Extra"].grid.node == new.node
    assert new.node.get("_MiN_unloaded")
    assert streams.stream_for_holder(ds.holder.object) is stream
    assert note.label == "My notes" and tuple(note.location) == (500, 300)

    monkeypatch.setattr(import_pipeline, "prepare_data", prepare)
    with ds.volume() as volume:
        assert ds.volume.sources["New"].node == new.node
        assert volume.import_grid(source).node == new.node
        new.node.inputs["Include"].default_value = False
    assert not new.node.get("_MiN_unloaded")
    assert not new.node.inputs["Include"].default_value
    assert len(ds.volume.sources) == 2
    assert new.node.inputs["original_path"].default_value == str(sources[1])


def test_live_surface_dependency_keeps_hidden_volume(sources):
    ds = micn.open(sources[0])
    channel = next(iter(ds.volume.channels.values()))
    with ds.surface() as surface:
        grid = surface.read_grid(channel)
        surface.add_channel("Reconstruction", mesh=g.GridToMesh(grid=grid).o.mesh)
    ds.volume.object.hide_set(True)
    stream = streams.stream_for_holder(ds.holder.object)
    stream.sync_imports()
    assert stream.channels[0].enabled
    channel.import_node.node.inputs["Include"].default_value = False
    stream.sync_imports()
    assert not stream.channels[0].enabled

@pytest.mark.parametrize("kind", ["volume", "surface", "labelmask"])
def test_representation_identity(sources, kind):
    ds = micn.Dataset()
    count = len(bpy.data.objects)
    handle = getattr(ds, kind)
    assert type(handle) is micn.MultiChannelObject and handle.dataset is ds
    assert not handle.exists and not handle.channels
    with pytest.raises(RuntimeError, match="representation"):
        _ = handle.object
    with pytest.raises(RuntimeError, match="with ds"):
        handle.read_grid(None)
    assert len(bpy.data.objects) == count

    with handle() as active:
        assert active is handle is getattr(ds, kind)
        obj, tree, material = active.object, active.node_tree, active.material
        assert active.bundle_socket.socket.node == tree.nodes["Channel Bundle"]
        active.object.hide_render = True
        with pytest.raises(RuntimeError, match="already being edited"):
            with handle.edit():
                pass
        if kind == "volume":
            grid = active.import_grid(sources[0])
            active.add_channel("Signal", grid=grid.o.grid)
        else:
            active.add_channel("Signal", mesh=g.Cube().o.mesh)
    assert active.object == obj and active.object.hide_render
    assert active.material == material and active.node_tree == tree
    assert "Signal" in active.channels
    with pytest.raises(RuntimeError, match="with ds"):
        active.read_grid(None)
    with active.edit() as again:
        assert again is handle
        assert again.object == obj and again.material == material
    attached = micn.Dataset.from_holder(ds.holder.object)
    other = getattr(attached, kind)
    with other() as wrapped:
        assert wrapped is other and wrapped.object == obj
    obj.parent = None
    assert not handle.exists and not other.exists
    with handle() as replacement:
        assert replacement is active and replacement.object != obj
        assert other.object == replacement.object
        assert not other.channels


@pytest.mark.parametrize("extra_import", [False, True])
def test_custom_mesh_in_label_tree_survives_default_updates(sources, extra_import):
    model = micn.DatasetModel.from_file(sources[0])
    # Loading the default first reserves the only slot in this reload model.
    ds = micn.load(model) if extra_import else micn.Dataset()
    with ds.labelmask() as meshes:
        raw = meshes.import_grid(model.channels[0].source)
        path = g.GridToMesh(grid=raw.o.grid, threshold=.47)
        channel = meshes.add_channel("Outline", mesh=path.o.mesh)
        channel.expose_input("Cutoff", path.i.threshold)
        assert not channel.shader.color_lut.inputs["Fac"].is_linked
    attached = micn.Dataset.from_holder(ds.holder.object)
    node = raw.node
    tree = attached.labelmask.node_tree
    attached.update(model, update_data=False)
    assert node.inputs["Include"].default_value and not node.get("_MiN_unloaded")
    attached.update(model)
    live = attached.labelmask.channels["Outline"]
    assert live.identifier == channel.identifier
    assert live.mesh.node == path.node and live.shader.frame == channel.shader.frame
    assert live.inputs["Cutoff"].value == pytest.approx(.47)
    assert attached.labelmask.sources[model.channels[0].source.name].node == node
    assert not node.get("_MiN_unloaded")
    assert node.inputs["Include"].default_value
    assert attached.labelmask.node_tree == tree
    assert not any(n.name.startswith("GRID_TO_MESH_") for n in tree.nodes)


def test_multichannel_rejects_mixed_inputs_before_mutation(sources):
    ds = micn.Dataset()
    with ds.volume() as volume:
        grid = volume.import_grid(sources[0]).o.grid
        cube = g.Cube().o.mesh
        with pytest.raises(TypeError, match="grid="):
            volume.add_channel("Wrong", mesh=cube)
        with pytest.raises(TypeError, match="grid="):
            volume.add_channel("Both", grid=grid, mesh=cube)
        with pytest.raises(TypeError, match="Shader"):
            volume.add_channel("Wrong", grid=grid, shader=micn.MeshShader())
        assert not volume.channels
        signal = volume.add_channel("Original", grid=grid)
        with pytest.raises(TypeError, match="grid="):
            volume.replace_channel("Original", mesh=cube)
        assert signal.grid.socket == grid.socket
    with ds.surface() as meshes:
        with pytest.raises(TypeError, match="mesh="):
            meshes.add_channel("Wrong", grid=meshes.read_grid(signal))
        assert not meshes.channels
