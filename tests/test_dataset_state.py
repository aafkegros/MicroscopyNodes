"""Holder-backed identity, live graph access, and GUI/Python round trips."""


import bpy
import numpy as np
import pytest
import tifffile

import microscopynodes as min
from microscopynodes import Dataset
from microscopynodes.streaming import handlers
from microscopynodes.ui.preferences import addon_preferences


@pytest.fixture
def sources(tmp_path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    prefs = addon_preferences()
    old = prefs.ram_view
    prefs.ram_view = "NONE"
    paths = [tmp_path / f"{name}.tif" for name in ("DNA", "Signal")]
    for path in paths:
        tifffile.imwrite(path, np.arange(1024, dtype="u2").reshape(2, 8, 8, 8),
                         imagej=True, metadata={"axes": "TZYX"})
    try:
        yield paths
    finally:
        handlers.stop_streams()
        prefs.ram_view = old


def mixed(sources, storage="PATH"):
    channels = [min.SourceModel.from_file(path, name=path.stem) for path in sources]
    channels[1].affine[0][3] = 2.25
    channels[0] = min.ChannelModel(source=channels[0], viz=min.ChannelVizModel(surface=True))
    return min.Dataset(channels=channels, cache_option=storage, cache_path=sources[0].parent)


@pytest.mark.parametrize("storage", ["PATH", "IN_RAM"])
def test_live_views(sources, storage):
    ds = mixed(sources, storage)
    assert type(ds) is min.Dataset is Dataset
    holder = ds.holder.object
    holder.name = "Renamed"
    assert "_MiN_dataset" not in holder
    attached = min.Dataset.from_holder(holder)
    assert not hasattr(attached, "model")
    assert list(attached.volume.sources) == ["DNA", "Signal"]
    assert attached.volume.sources["DNA"].node != attached.surface.sources["DNA"].node
    assert attached.volume.node_tree == ds.volume.node_tree
    assert attached.volume.material == ds.volume.material
    assert attached.volume.channels["Signal"].import_node.node == attached.volume.sources["Signal"].node
    for i, path in enumerate(sources):
        entry = ds.volume.channels[path.stem]
        assert entry.import_node.node == ds.volume.sources[path.stem].node
        assert entry.import_node.node.name == f"IMPORT_ch_id{i}"
        assert entry.import_node.node.inputs["channel_ix"].default_value == 0
        assert entry.import_node.node.inputs["original_path"].default_value == str(path)
        assert entry.visible
    assert ds.surface.channels["DNA"].identifier != ds.volume.channels["DNA"].identifier
    assert ds.surface.channels["DNA"].mesh is not None
    assert not attached.labelmask.exists
    with pytest.raises(ValueError, match="holder"):
        min.Dataset.from_holder(ds.volume.object)

    entry = ds.volume.channels["DNA"]
    output_id = entry.identifier
    tree = ds.volume.node_tree
    tree.nodes["IMPORT_ch_id0"].name = "Edited Import"
    bundle = tree.nodes["Channel Bundle"]
    bundle.bundle_items[0].name = "Renamed in Blender"
    assert ds.volume.channels["Renamed in Blender"].identifier == output_id
    assert entry.import_node.node == ds.volume.sources["DNA"].node
    shader = ds.volume.material.node_tree
    combined = shader.nodes["Add Shaders"]
    combined.node_tree = min.nodes.shader.AddShaders.create_group(3)
    inputs = combined.inputs
    branch = inputs[0].links[0].from_socket
    shader.links.remove(inputs[0].links[0])
    shader.links.new(branch, inputs[2])
    assert entry.shader_slot == 2
    assert attached.volume.channels["Renamed in Blender"].shader_slot == 2
    assert ds.volume.channels["Signal"].shader_slot == 1
    assert ds.surface.channels["DNA"].shader_slot == 0
    bundle.bundle_items.new("FLOAT", "Derived")
    tree.links.new(bundle.inputs[0].links[0].from_socket, bundle.inputs["Derived"])
    derived = attached.volume.channels["Derived"]
    assert derived.import_node.node == entry.import_node.node == attached.volume.sources["DNA"].node
    assert derived.grid is not None and derived.shader_slot is None

    surface = ds.surface.object
    surface.parent = None
    assert not attached.surface.exists
    surface.parent = holder
    assert attached.surface.object == surface


def test_reload_follows_active_dataset(sources):
    from microscopynodes.ui.properties import _follow_active_object

    scene = bpy.context.scene
    first, second = [Dataset(path, cache_option="PATH", cache_path=path.parent) for path in sources]
    nested = bpy.data.objects.new("Annotation", None)
    scene.collection.objects.link(nested)
    nested.parent = second.volume.object

    def select(obj):
        if obj is not None:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        # Background tests have no UI event loop to dispatch the message bus.
        _follow_active_object()

    select(first.holder.object)
    assert scene.MiN_reload == first.holder.object
    assert scene.MiN_input_file == str(sources[0])
    scene.MiN_cache_option = "IN_RAM"
    select(first.axes.object)
    select(first.volume.object)
    assert scene.MiN_cache_option == "IN_RAM"

    wm = bpy.context.window_manager
    wm.MiN_load_running = True
    try:
        select(second.slicecube.object)
        assert scene.MiN_reload == first.holder.object
    finally:
        wm.MiN_load_running = False
    select(nested)
    assert scene.MiN_reload == second.holder.object
    assert scene.MiN_input_file == str(sources[1])
    assert scene.MiN_cache_option == "PATH"

    nested.parent = None
    select(None)
    select(nested)
    assert scene.MiN_reload == second.holder.object


def test_single_file_panel_cannot_replace_mixed_graph(sources):
    from microscopynodes.ui.settings import parse_blender_ui

    ds = mixed(sources)
    bpy.context.scene.MiN_reload = ds.holder.object
    with pytest.raises(ValueError, match="one source file"):
        parse_blender_ui()


@pytest.mark.parametrize("data, settings", [(True, False), (False, True), (True, True)])
def test_reload_respects_explicit_settings_flag(sources, data, settings):
    scene = bpy.context.scene
    scene.MiN_input_file = str(sources[0])
    scene.MiN_cache_option = "PATH"
    scene.MiN_cache_path = str(sources[0].parent)
    scene.MiN_channelList[0].name = "DNA"
    scene.MiN_channelList[0].volume = True
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    ds = min.Dataset.from_holder(scene.MiN_reload)
    tree = ds.volume.node_tree
    tree.nodes["IMPORT_ch_id0"].name = "Edited Import"
    bundle = tree.nodes["Channel Bundle"]
    bundle.bundle_items[0].name = "Renamed in Blender"
    shader = ds.volume.material.node_tree
    branch = shader.nodes["Add Shaders"].inputs[0].links[0].from_socket
    emission = branch.node.inputs["Emission / Scattering"]
    original_emission = emission.default_value
    emission.default_value = 0.37
    ramp = ds.volume.channels["Renamed in Blender"].shader.color_lut.color_ramp
    original_position = ramp.elements[0].position
    ramp.elements[0].position = 0.17
    # Custom connections and unregistered bundle entries belong to Blender.
    reroute = tree.nodes.new("NodeReroute")
    tree.links.new(bundle.inputs[0].links[0].from_socket, reroute.inputs[0])
    tree.links.new(reroute.outputs[0], bundle.inputs[0])
    bundle.bundle_items.new("FLOAT", "Derived")
    # No panel edits. Update Settings alone decides whether defaults are reapplied.
    scene.MiN_update_data = data
    scene.MiN_update_settings = settings
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    assert ds.volume.channels["DNA" if settings else "Renamed in Blender"].shader_slot == 0
    assert emission.default_value == pytest.approx(original_emission if settings else 0.37)
    assert ramp.elements[0].position == pytest.approx(original_position if settings else 0.17)
    assert bundle.inputs[0].links[0].from_node == reroute
    assert bundle.inputs.get("Derived") is not None


def test_reopen_offline(sources, tmp_path, monkeypatch):
    ds = mixed(sources)
    holder = ds.holder.object
    name = holder.name
    path = str(tmp_path / "saved.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False)
    sources[1].rename(tmp_path / "moved.tif")
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    holder = bpy.data.objects[name]
    monkeypatch.setattr("microscopynodes.io.readers.open_source_array",
                        lambda *a, **k: pytest.fail("Reading source on attach"))
    restored = min.Dataset.from_holder(holder)
    assert restored.volume.sources["Signal"].path == str(sources[1])
    signal = restored.volume.channels["Signal"]
    assert signal.import_node.node.inputs["original_path"].default_value == str(sources[1])
    assert signal.shader_slot == 1
    with restored.volume() as volume:
        min.recipes.volume(volume, np.ones((4, 4, 4)), name="New")
    with restored.multichannel("Computed") as volume:
        volume.import_grid(np.ones((4, 4, 4)), name="Derived")
    assert set(restored.volume.sources) == {"DNA", "Signal", "New"}
    assert list(restored.objects["Computed"].sources) == ["Derived"]
    assert signal.shader_slot == 1


def test_ram_progress_and_errors_per_source(sources, monkeypatch):
    ds = mixed(sources, "IN_RAM")
    scene = bpy.context.scene
    scene.MiN_reload = ds.holder.object
    stream = handlers.stream_for_holder(ds.holder.object)
    monkeypatch.setattr(stream, "refresh", lambda **kwargs: None)
    for channel, path in zip(stream.channels, sources):
        channel.error = "Missing sample"
    handlers._refresh_scene(scene)
    assert scene.MiN_progress_str.splitlines() == [
        "RAM error: DNA.tif · Missing sample", "Signal.tif · Missing sample"]
    assert len(scene.MiN_ram_status.splitlines()) == 2


def test_file_progress_per_source(sources):
    from microscopynodes.importing.progress import log
    mixed(sources)
    lines = bpy.context.scene.MiN_progress_str.splitlines()
    assert len(lines) == 2
    for line, path in zip(lines, sources):
        assert line.startswith(path.name + " · write vdb")
    log("unrelated")
    assert bpy.context.scene.MiN_progress_str == "unrelated"


def test_legacy_recovery_is_read_only(sources):
    ds = mixed(sources)
    holder = ds.holder.object
    for obj in (ds.volume, ds.surface):
        bundle = obj.node_tree.nodes["Channel Bundle"]
        for i, item in enumerate(bundle.bundle_items):
            bundle[f"channel_ch_id{i}"] = item.name
        for node in obj.node_tree.nodes:
            for key in list(node.keys()):
                if key.startswith("_MiN_"):
                    del node[key]
    entry = min.Dataset.from_holder(holder).volume.channels["DNA"]
    assert entry.import_node.node.name == "IMPORT_ch_id0"
    assert entry.shader_slot == 0
    assert "_MiN_source_id" not in entry.import_node.node


@pytest.mark.parametrize("storage", ["PATH", "IN_RAM"])
def test_batch_from_empty_and_attached_handles(sources, storage):
    ds = min.Dataset(name="Batch", cache_option=storage, cache_path=sources[0].parent)
    attached = min.Dataset.from_holder(ds.holder.object)
    live = attached.volume.sources
    assert not live
    inputs = [min.SourceModel.from_file(path, name=path.stem) for path in sources]
    with ds.volume() as volume:
        prepared = [min.recipes.volume(volume, src).import_node for src in inputs]
    assert [ch.node["_MiN_source_id"] for ch in prepared] == ["ch_id0", "ch_id1"]
    assert [ch.ix for ch in inputs] == [0, 0]
    assert list(live) == ["DNA", "Signal"]
    assert live["DNA"].node == ds.volume.channels["DNA"].import_node.node
    signal = live["Signal"]
    node = signal.node
    node.label = "Edited"
    assert signal.node.label == "Edited" and "Signal" not in ds.volume.sources
    assert ds.volume.channels["Signal"].import_node.node.label == "Edited"
    ds.volume.channels["Signal"].inputs["Include"].value = False
    extra = [min.SourceModel.from_array(np.ones((4, 4, 4)), name=name) for name in ("X", "Y")]
    with pytest.raises(ValueError, match="units"):
        with attached.volume() as volume:
            min.recipes.volume(volume, np.ones((4, 4, 4)), unit="nm", name="X")
    assert "X" not in live
    with attached.volume() as volume:
        added = [min.recipes.volume(volume, src).import_node for src in extra]
    assert [ch.node["_MiN_source_id"] for ch in added] == ["ch_id2", "ch_id3"]
    assert set(ds.volume.sources) == {"DNA", "Edited", "X", "Y"}
    assert not attached.volume.channels["Signal"].included
    if storage == "IN_RAM":
        stream, = handlers._streams
        assert [c.enabled for c in stream.channels] == [True, False, True, True]
    ds.volume.node_tree.nodes.remove(node)
    assert "Edited" not in live
    # The old shader stays connected, but the removed import's ID is free.
    original = ds.volume.channels["Signal"]
    ramp = original.shader.color_lut
    another = min.SourceModel.from_array(np.ones((2, 4, 4, 4)), axes_order="czyx", channel=1, name="Z")
    with attached.volume() as volume:
        last = min.recipes.volume(volume, another)
    assert last.import_node.node["_MiN_source_id"] == "ch_id1"
    assert original.shader.color_lut == ramp and last.shader.color_lut != ramp
    assert original.shader_slot == 1 and last.shader_slot == 4
    assert ds.volume.channels["Signal"].import_node is None
    assert ds.volume.channels["Z"].import_node.node == ds.volume.sources["Z"].node


def test_append_preserves_edited_timing(sources):
    from bpy_extras.anim_utils import animdata_get_channelbag_for_assigned_slot
    from microscopynodes.blender.keyframes import REQUESTED_PATH

    ds = min.Dataset(sources[0])
    holder = ds.holder.object
    bag = animdata_get_channelbag_for_assigned_slot(holder.animation_data)
    curve = bag.fcurves.find(REQUESTED_PATH)
    curve.keyframe_points[1].co.x = 20
    added = min.SourceModel.from_array(np.ones((5, 4, 4, 4)), axes_order="tzyx", name="Long")
    with min.Dataset.from_holder(holder).volume() as volume:
        min.recipes.volume(volume, added)
    assert tuple(holder["_MiN_frame_range"]) == (0, 4)
    assert bag.fcurves.find(REQUESTED_PATH).keyframe_points[1].co.x == 20


def test_live_sources_include_pending_imports(sources, monkeypatch):
    ds = min.Dataset()
    attached = min.Dataset.from_holder(ds.holder.object)
    live = attached.volume.sources
    with ds.volume() as volume:
        node = volume.import_grid(sources[0], name="DNA").node
        assert live["DNA"].node == node and node.get("_MiN_unloaded")
    assert live["DNA"].node == node and not node.get("_MiN_unloaded")
    with attached.volume() as volume:
        assert volume.sources["DNA"].node == node
        unused = volume.import_grid(sources[1], name="Unused")
        volume.node_tree.nodes.remove(unused.node)
    assert list(ds.volume.sources) == ["DNA"]
    assert len(handlers.stream_for_holder(ds.holder.object).channels) == 1
    monkeypatch.setattr(handlers, "stream_for_holder", lambda *_: pytest.fail("Reading stream registry"))
    assert attached.volume.sources["DNA"].path == str(sources[0])
    assert live["DNA"].channel_index == 0


def test_append_recovers_stopped_ram_reader(sources):
    ds = min.Dataset(sources[0])
    handlers.stop_streams()
    attached = min.Dataset.from_holder(ds.holder.object)
    before = list(attached.volume.sources)
    with attached.volume() as volume:
        min.recipes.volume(volume, sources[1], name="Extra")
    assert list(ds.volume.sources) == before + ["Extra"]
    assert len(handlers.stream_for_holder(ds.holder.object).channels) == 2


def test_duplicate_sources_and_custom_outputs(sources):
    ds = min.Dataset()
    inputs = [min.SourceModel.from_file(path, name="Signal") for path in sources]
    with ds.volume() as volume:
        names = [min.recipes.volume(volume, src).import_node.node.label for src in inputs]
    assert names == ["Signal", "Signal_001"]
    assert [ch.name for ch in inputs] == ["Signal", "Signal"]
    with ds.volume() as volume:
        copy = volume.add_channel("Signal", grid=volume.channels["Signal"].grid)
    assert copy.name == "Signal_002"
    attached = min.Dataset.from_holder(ds.holder.object)
    with attached.volume() as volume:
        added = min.recipes.volume(volume, inputs[1]).import_node
    assert added.node.label == "Signal_003"
    assert ds.volume.sources[added.node.label].path == str(sources[1])
    assert ds.volume.channels[added.node.label].shader.attribute.attribute_name == added.node.label
    node = ds.volume.sources["Signal_001"].node
    node.label = "Signal"
    assert ds.volume.sources["Signal_001"].node == node
    assert node.label == "Signal"
