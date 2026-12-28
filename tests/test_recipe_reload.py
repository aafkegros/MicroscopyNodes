"""Recipes reload around independent Blender imports."""
import bpy
import databpy as db
import numpy as np
import pytest

import microscopynodes as micn
from microscopynodes.streaming import handlers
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
        reader = handlers.stream_for_holder(ds.holder.object)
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
        assert handlers.stream_for_holder(ds.holder.object) is None
    ds.update(micn.DatasetModel.from_file(sources[0], cache_option=destination, cache_path=tmp_path))
    output = ds.objects["Custom"].channels["Output"]
    current = output.import_node
    assert current.path == str(sources[1]) and output.included
    np.testing.assert_array_equal(current.affine, np.diag([3., 1., 1., 1.]))
    reader = handlers.stream_for_holder(ds.holder.object)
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
    reader = handlers.stream_for_holder(ds.holder.object)
    assert a.node != b.node
    assert reader.last_budget == 8 << 20
    assert sum(handlers.pool.limits[reader.registration].values()) == 2 << 20
    assert a.node.inputs["Vertex Offset"].default_value == b.node.inputs["Vertex Offset"].default_value
    b.node.inputs["Scale Mode"].default_value = "Multiscale"
    handlers._refresh_scene(bpy.context.scene)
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
        live = handlers.stream_for_holder(holder)
        with pytest.raises(ValueError, match="changed during preparation"):
            import_pipeline.apply_import(job)
        assert handlers.stream_for_holder(holder) is live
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
    reader = handlers.stream_for_holder(ds.holder.object)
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


def duplicate_import(node):
    """Use Blender's actual Duplicate operator, including copied ID properties."""
    tree = node.id_data
    for current in tree.nodes:
        current.select = current == node
    tree.nodes.active = node
    area = next(a for a in bpy.context.screen.areas if a.type == "VIEW_3D")
    try:
        area.type = "NODE_EDITOR"
        area.ui_type = "GeometryNodeTree"
        space = area.spaces.active
        space.pin = True
        space.node_tree = tree
        window = next(r for r in area.regions if r.type == "WINDOW")
        with bpy.context.temp_override(area=area, region=window):
            assert bpy.ops.node.duplicate() == {"FINISHED"}
        duplicate, = (n for n in tree.nodes if n.select and n != node)
        return duplicate
    finally:
        area.type = "VIEW_3D"


@pytest.mark.parametrize("storage", ["IN_RAM", "PATH"])
def test_duplicate_recipe_reload_and_replacement(sources, tmp_path, storage):
    model = micn.DatasetModel.from_file(sources[0], surface=True, cache_option=storage, cache_path=tmp_path)
    ds = micn.Dataset(model)
    channel, = ds.volume.channels.values()
    sibling, = ds.surface.channels.values()
    original = channel.import_node.node
    duplicate = duplicate_import(original)
    initial = original["_MiN_binding_id"]
    assert duplicate["_MiN_binding_id"] == initial == sibling.import_node.node["_MiN_binding_id"]
    assert duplicate["_MiN_bundle_socket"] == original["_MiN_bundle_socket"]
    # Node names are editable. Even the original name cannot grant recipe ownership.
    original.name = "Renamed"
    duplicate.name = "IMPORT_ch_id0"
    duplicate.label = "Copy"
    copied = ds.volume.sources["Copy"]
    assert copied.node == duplicate and channel.import_node.node == original
    copied.update_affine(np.diag([2., 1., 1., 1.]))
    assert channel.import_node.affine[0, 0] != 2.
    ds.update(model)
    assert copied.node["_MiN_binding_id"] == initial and copied.affine[0, 0] == 2.
    assert channel.import_node.node == original and original["_MiN_binding_id"] != initial
    assert len(ds.volume.channels) == 1
    copied.update_source(sources[1])
    other = duplicate["_MiN_binding_id"]
    assert other not in {initial, original["_MiN_binding_id"]}
    assert copied.path == str(sources[1])
    assert channel.import_node.path == sibling.import_node.path == str(sources[0])
    if storage == "IN_RAM":
        reader = handlers.stream_for_holder(ds.holder.object)
        assert any(c.nodes == [duplicate] and c.channel.data.source == str(sources[1]) for c in reader.channels)
    ds.update(model, update_data=False)
    assert duplicate["_MiN_binding_id"] == other and duplicate.label == "Copy"


def test_binding_history_and_restart(sources, tmp_path):
    ds = micn.Dataset(sources[0])
    holder = ds.holder.object.name
    original, = ds.volume.sources.values()
    first = original.node["_MiN_binding_id"]
    bpy.ops.ed.undo_push(message="Original binding")
    original.update_source(sources[1])
    second = original.node["_MiN_binding_id"]
    assert first != second
    bpy.ops.ed.undo_push(message="New binding")

    def current():
        restored = micn.Dataset.from_holder(bpy.data.objects[holder])
        node, = restored.volume.sources.values()
        return node.node["_MiN_binding_id"], node.path

    assert bpy.ops.ed.undo() == {"FINISHED"}
    assert current() == (first, str(sources[0]))
    assert bpy.ops.ed.redo() == {"FINISHED"}
    assert current() == (second, str(sources[1]))
    path = str(tmp_path / "bindings.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    assert current() == (second, str(sources[1]))
    handlers.restart_reader()
    reader = handlers.stream_for_holder(bpy.data.objects[holder])
    active, = reader.channels
    assert active.channel.binding_id == second
    assert active.channel.data.source == str(sources[1])


def test_copy_recovers_independently_after_reopen(sources, tmp_path):
    ds = micn.Dataset(sources[0])
    holder = ds.holder.object.name
    original, = ds.volume.sources.values()
    duplicate = duplicate_import(original.node)
    duplicate.label = "Offline"
    ds.volume.sources["Offline"].update_source(sources[1])
    assert duplicate["_MiN_source_id"] == original.node["_MiN_source_id"]
    offline_id = duplicate["_MiN_binding_id"]
    path = str(tmp_path / "copied.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    ds = micn.Dataset.from_holder(bpy.data.objects[holder])
    offline = sources[1].rename(tmp_path / "offline.tif")
    handlers.restart_reader()
    reader = handlers.stream_for_holder(ds.holder.object)
    assert set(reader.unavailable) == {offline_id}
    bpy.context.scene.frame_set(1)
    active, = reader.channels
    original_output, = ds.volume.channels.values()
    assert active.nodes == [original_output.import_node.node] and active.key[0] == 1
    assert "offline" in ds.volume.sources["Offline"].node.import_error
    offline.rename(sources[1])
    handlers.restart_reader()
    reader = handlers.stream_for_holder(ds.holder.object)
    assert not reader.unavailable and len(reader.channels) == 2
    assert {c.channel.data.source for c in reader.channels} == set(map(str, sources))
    ds.volume.node_tree.nodes.remove(ds.volume.sources["Offline"].node)
    reader.refresh(interactive=False)
    assert len(reader.channels) == 1 and reader.channels[0].nodes == [original_output.import_node.node]


def test_settings_follow_recipe_after_changing_file_channel(sources):
    data = np.arange(2 * 4**3, dtype="float32").reshape(2, 4, 4, 4)
    model = micn.DatasetModel.from_array(data, axes_order="czyx", channel_names=["A", "B"])
    ds = micn.Dataset(model)
    first, second = ds.volume.channels.values()
    first.import_node.update_source(data, axes_order="czyx", channel=1)
    assert first.import_node.channel_index == second.import_node.channel_index == 1
    current = first.import_node.node["_MiN_binding_id"]
    model.channels[0].viz.opacity = .25
    model.channels[1].viz.opacity = .75
    ds.update(model, update_data=False)
    assert first.shader.opacity == pytest.approx(.25)
    assert second.shader.opacity == pytest.approx(.75)
    assert first.import_node.node["_MiN_binding_id"] == current
    ds.update(model)
    assert len(ds.volume.sources) == 2
    assert (first.import_node.channel_index, second.import_node.channel_index) == (0, 1)
