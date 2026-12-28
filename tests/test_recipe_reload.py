"""Recipes reload around independent Blender imports."""
import bpy
import databpy as db
import numpy as np
import pytest

import microscopynodes as micn
from microscopynodes.blender_state import streams
from .test_dataset_state import sources


@pytest.mark.parametrize("storage", ["IN_RAM", "PATH"])
def test_script_before_and_after_recipe(sources, storage):
    ds = micn.Dataset(name="Mixed", cache_option=storage, cache_path=sources[0].parent)
    with ds.volume() as volume:
        first = volume.import_grid(sources[1], name="Independent")
        output = volume.add_channel("Signal", grid=first.o.grid)
    output.shader.opacity = .27
    frame = output.shader.frame
    first.node.name = "My input"
    first.update_affine(np.diag([2., 1., 1., 1.]))
    model = micn.DatasetModel.from_file(sources[0], cache_option=storage, cache_path=sources[0].parent)
    ds.update(model)
    recipe = next(n for n in ds.volume.sources.values() if n.node != first.node)
    with ds.multichannel("Annotations") as overlay:
        unused = overlay.import_grid(sources[1], name="Independent")
        unused.node.inputs["Include"].default_value = False
    if storage == "PATH":
        sources[1].rename(sources[1].with_suffix(".offline"))
    attached = micn.Dataset.from_holder(ds.holder.object)
    attached.update(model)
    assert len(ds.volume.sources) == 2
    assert ds.volume.sources[recipe.node.label].node == recipe.node
    assert first.node.name == "My input" and first.path == str(sources[1])
    assert output.import_node.node == first.node and output.included
    assert output.shader.frame == frame and output.shader.opacity == pytest.approx(.27)
    assert not unused.node.inputs["Include"].default_value
    assert not unused.node.get("_MiN_unloaded") and not first.node.get("_MiN_unloaded")
    np.testing.assert_array_equal(first.affine, np.diag([2., 1., 1., 1.]))
    if storage == "IN_RAM":
        bpy.context.scene.frame_set(1)
        reader = streams.stream_for_holder(ds.holder.object)
        assert len(reader.channels) == 3
        assert {n for c in reader.channels for n in c.nodes} == {recipe.node, first.node}
        assert all(c.key[0] == 1 for c in reader.channels if c.enabled)


def test_gui_reload_preserves_scripted_array(sources):
    scene = bpy.context.scene
    scene.MiN_cache_option = "IN_RAM"
    scene.MiN_input_file = str(sources[0])
    scene.MiN_channelList[0].volume = True
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    ds = micn.Dataset.from_holder(scene.MiN_reload)
    extra = np.arange(64, dtype="f4").reshape(4, 4, 4)
    with ds.volume() as volume:
        raw = volume.import_grid(extra, name="Independent")
        entry = volume.add_channel("Processed", grid=raw.o.grid)
    entry.shader.opacity = .12
    scene.MiN_update_settings = scene.MiN_update_data = True
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    assert entry.import_node.node == raw.node and entry.included
    assert entry.shader.opacity == pytest.approx(.12)
    start = raw.node.inputs["Vertex Offset"].default_value * 3
    packed = db.named_attribute(ds.holder.object, "position").reshape(-1)
    np.testing.assert_allclose(packed[start:start + extra.size], extra.reshape(-1) / 63)


@pytest.mark.parametrize("destination", ["PATH", "IN_RAM"])
def test_reload_preserves_independent_ram_file(sources, destination, tmp_path):
    ds = micn.Dataset(sources[0])
    with ds.multichannel("Custom") as obj:
        raw = obj.import_grid(sources[1], name="Extra")
        obj.add_channel("Output", grid=raw.o.grid)
    raw.update_affine(np.diag([3., 1., 1., 1.]))
    if destination == "IN_RAM":
        holder = ds.holder.object.name
        path = str(tmp_path / "restored.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False)
        bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
        ds = micn.Dataset.from_holder(bpy.data.objects[holder])
        assert streams.stream_for_holder(ds.holder.object) is None
    ds.update(micn.DatasetModel.from_file(sources[0], cache_option=destination, cache_path=tmp_path))
    output = ds.objects["Custom"].channels["Output"]
    current = output.import_node
    assert current.path == str(sources[1]) and output.included
    np.testing.assert_array_equal(current.affine, np.diag([3., 1., 1., 1.]))
    reader = streams.stream_for_holder(ds.holder.object)
    assert current.node.inputs["Source"].default_value == "In RAM"
    assert any(current.node in c.nodes and c.key for c in reader.channels)
    recipe, = ds.volume.sources.values()
    assert recipe.node.applied_settings.cache_option == destination


def test_matching_scripted_inputs_share_recipe_budget(sources, monkeypatch):
    from microscopynodes.ui.preferences import addon_preferences

    monkeypatch.setattr(addon_preferences(), "ram_limit_mib", 8)
    ds = micn.Dataset()
    source = micn.SourceModel.from_file(sources[0])
    with ds.multichannel("A") as first:
        a = first.import_grid(source, resolution=0)
    with ds.multichannel("B") as second:
        b = second.import_grid(sources[0], resolution=0)
    reader = streams.stream_for_holder(ds.holder.object)
    assert a.node != b.node
    assert reader.last_budget == 8 << 20
    assert sum(streams.pool.limits[reader.registration].values()) == 2 << 20
    assert a.node.inputs["Vertex Offset"].default_value == b.node.inputs["Vertex Offset"].default_value
    b.node.inputs["Scale Mode"].default_value = "Multiscale"
    streams._refresh_scene(bpy.context.scene)
    assert reader.last_budget == 4 << 20
    assert a.node.inputs["Scale Mode"].default_value == "Static Scale"


def test_reload_cannot_overwrite_a_new_binding(sources):
    from microscopynodes.blender_state import import_pipeline

    model = micn.DatasetModel.from_file(sources[0])
    ds = micn.Dataset(model)
    with ds.volume() as volume:
        extra = volume.import_grid(sources[1], name="Independent")
    holder = ds.holder.object
    job = import_pipeline.prepare_data(import_pipeline.build_request(model, holder=holder))
    try:
        extra.update_source(micn.SourceModel.from_array(np.ones((4, 4, 4)), name="Changed"))
        live = streams.stream_for_holder(holder)
        with pytest.raises(ValueError, match="changed during preparation"):
            import_pipeline.apply_import(job)
        assert streams.stream_for_holder(holder) is live
        assert extra.path.startswith("array://")
    finally:
        job.close()


def test_retry_leaves_disabled_recipe_alone(sources):
    model = micn.DatasetModel.from_file(sources[0], cache_option="IN_RAM")
    model.channels[0].viz.surface = True
    ds = micn.Dataset(model)
    original = next(iter(ds.volume.sources.values())).node
    model.channels[0].viz.volume = False
    ds.update(model)
    assert original.get("_MiN_unloaded")
    with ds.volume() as volume:
        extra = volume.import_grid(sources[0], name=original.label)
    assert extra.node != original
    assert original.get("_MiN_unloaded")
    assert not extra.node.get("_MiN_unloaded")


def test_reload_requires_live_bundle_association(sources, monkeypatch):
    from microscopynodes.blender_objects import recipes

    model = micn.DatasetModel.from_file(sources[0], cache_option="IN_RAM")
    ds = micn.Dataset(model)
    node = next(iter(ds.volume.sources.values())).node
    bundle = ds.volume.node_tree.nodes["Channel Bundle"]
    reader = streams.stream_for_holder(ds.holder.object)
    stream = next(c for c in reader.channels if node in c.nodes)
    updates = []
    monkeypatch.setattr(recipes, "update_histogram", lambda *args: updates.append(args))
    recipes.refresh_histogram(ds.volume, stream.channel, stream.nodes)
    assert len(updates) == 1
    next(iter(ds.volume.channels.values())).remove_input("Include")
    bundle.bundle_items.remove(bundle.bundle_items[0])
    recipes.refresh_histogram(ds.volume, stream.channel, stream.nodes)
    assert len(updates) == 1
    node.label = "Detached"
    node.inputs["Include"].default_value = False
    micn.Dataset.from_holder(ds.holder.object).update(model, update_data=False)
    assert node.label == "Detached"
    assert not node.inputs["Include"].default_value


def test_reload_resolves_legacy_bundle_name(sources):
    model = micn.DatasetModel.from_file(sources[0], cache_option="IN_RAM")
    ds = micn.Dataset(model)
    node = next(iter(ds.volume.sources.values())).node
    bundle = ds.volume.node_tree.nodes["Channel Bundle"]
    bundle["channel_ch_id0"] = bundle.bundle_items[0].name
    del node["_MiN_source_id"]
    del node["_MiN_bundle_socket"]
    node.label = "Edited"
    micn.Dataset.from_holder(ds.holder.object).update(model, update_data=False)
    assert node.label == model.channels[0].source.name
    assert node["_MiN_bundle_socket"] == bundle.inputs[0].identifier
