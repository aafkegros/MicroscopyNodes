"""Integration boundaries shared by the GUI, background operator and Python."""
from pathlib import Path
from types import SimpleNamespace

import microscopynodes as min
import bpy
import numpy as np
import pytest
import tifffile

from microscopynodes import Dataset
from microscopynodes.importing import pipeline, reload
from microscopynodes.streaming import handlers
from microscopynodes.nodes.geometry.import_node import MicroscopyVolumeNode, MicroscopyLabelmaskNode
from microscopynodes.nodes.geometry.utilities._import_access import applied_settings
from microscopynodes.ui import operators
from microscopynodes.ui.preferences import addon_preferences


@pytest.fixture
def scene(tmp_path):
    scene = bpy.context.scene
    prefs = addon_preferences()
    old = scene.MiN_cache_option, scene.MiN_cache_path, prefs.ram_view
    scene.MiN_reload = None
    scene.MiN_cache_option = "PATH"
    scene.MiN_cache_path = str(tmp_path)
    scene.MiN_load_with_mask = False
    prefs.ram_view = "NONE"
    data = np.zeros((2, 8, 2, 8, 8), dtype="u2")
    data[:, 2:6, 0, 2:6, 2:6] = 100
    data[:, 1:5, 1, 1:5, 1:5] = 1
    data[1] = np.roll(data[1], 1, axis=-1)
    path = tmp_path / "time.tif"
    tifffile.imwrite(path, data, imagej=True, metadata={"axes": "TZCYX"})
    scene.MiN_input_file = str(path)
    scene.MiN_selected_array_option = "0"
    for ch in scene.MiN_channelList:
        ch.volume = ch.surface = ch.ix == 0
        ch.labelmask = ch.ix == 1
    try:
        yield scene
    finally:
        handlers.stop_streams()
        scene.MiN_reload = None
        scene.MiN_update_data = scene.MiN_update_settings = True
        scene.MiN_cache_option, scene.MiN_cache_path, prefs.ram_view = old


def signature(dataset, model):
    deps = bpy.context.evaluated_depsgraph_get()
    holder = dataset.holder.object
    result = [tuple(holder["_MiN_frame_range"]), tuple(holder["_MiN_dataset_intermediate_bbox"]),
              tuple(np.asarray(holder.matrix_world).flat), holder["_MiN_cache_option"]]
    for obj, ch in [(dataset.volume, model.channels[0]), (dataset.surface, model.channels[0]),
                    (dataset.labelmask, model.channels[1])]:
        group = obj.node_group
        node = group.nodes["IMPORT_" + ch.identifier]
        assert isinstance(node, MicroscopyVolumeNode if "Grid" in node.outputs else MicroscopyLabelmaskNode)
        assert node.inputs["Holder"].default_value == holder
        assert all(getattr(item, "default_attribute_name", "") != f"[{ch.identifier}_SWITCH_]"
                   for item in group.interface.items_tree)
        channel = obj.channels[reload.bundle_input(obj, ch).name]
        include = channel.inputs["Include"]
        link, = node.inputs["Include"].links
        assert link.from_node.type == "GROUP_INPUT"
        assert link.from_socket.identifier == include.identifier
        assert include.value and channel.included
        assert reload.bundle_input(obj, ch).is_linked
        evaluated = obj.object.evaluated_get(deps)
        mat = obj.object.data.materials[0]
        shader = mat.node_tree.nodes["Add Shaders"].inputs[channel.shader_slot]
        assert shader.is_linked
        result.append((
            tuple(np.asarray(evaluated.bound_box).flat), tuple(np.asarray(evaluated.matrix_world).flat),
            tuple(item.name for item in group.nodes["Channel Bundle"].bundle_items),
            tuple(s.default_value for s in node.inputs if s.name.startswith("Affine ")),
            tuple(node.inputs[key].default_value for key in ("channel_ix", "scale", "original_path")),
            shader.links[0].from_node.node_tree.name, channel.shader_slot, applied_settings(node),
        ))
    return result


def test_gui_background_and_direct_parity(scene):
    request = operators.gui_request(bpy.context)
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    expected = signature(Dataset.from_holder(scene.MiN_reload), request.model)
    assert expected[0] == (0, 1)
    scene.MiN_reload = None
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    holder = scene.MiN_reload
    assert signature(Dataset.from_holder(holder), request.model) == expected
    active = bpy.context.active_object
    selected = set(bpy.context.selected_objects)
    direct = pipeline.run_import(request)
    assert bpy.context.active_object == active
    assert set(bpy.context.selected_objects) == selected
    assert scene.MiN_reload == holder != direct.holder.object
    assert signature(direct, request.model) == expected

    path = scene.MiN_input_file
    scene.MiN_input_file = ""
    scene.MiN_channelList.clear()
    model = min.DatasetModel.from_file(path, cache_option="PATH", cache_path=scene.MiN_cache_path)
    for channel in model.channels:
        channel.viz.volume = channel.viz.surface = channel.source.ix == 0
        channel.viz.labelmask = channel.source.ix == 1
    ds = min.Dataset(model)
    assert signature(ds, request.model) == expected
    assert scene.MiN_reload is None and not scene.MiN_channelList
    assert not hasattr(ds, "model")
    first, = ds.volume.sources
    second, = ds.labelmask.sources
    assert ds.volume.channels[first].import_node.node == ds.volume.sources[first].node
    assert ds.volume.channels[first].visible
    assert ds.volume.material == ds.volume.object.data.materials[0]
    assert ds.volume.bundle_socket.node.id_data == ds.volume.node_tree
    assert ds.volume.channels[first].grid.node.id_data == ds.volume.node_tree
    assert ds.surface.channels[first].mesh.node.id_data == ds.surface.node_tree
    assert ds.labelmask.channels[second].mesh.node.id_data == ds.labelmask.node_tree


def test_cache_hit_and_panel_changes(scene, monkeypatch):
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    request = operators.gui_request(bpy.context)
    job = pipeline.prepare_data(request, modal=True)
    assert job.ready and job.worker is None
    scene.MiN_reload = None
    scene.MiN_channelList[0].name = "Later"
    scene.MiN_update_settings = False
    monkeypatch.setattr(pipeline, "generate_local_files", lambda *a, **k: pytest.fail("Second export"))
    try:
        result = pipeline.apply_import(job)
        assert result.holder.object == request.holder
        assert reload.bundle_input(result.volume, request.model.channels[0]).name != "Later"
        assert scene.MiN_reload is None
    finally:
        job.close()


def test_no_updates_skip_gui_parsing(scene, monkeypatch):
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    scene.MiN_update_data = scene.MiN_update_settings = False
    monkeypatch.setattr(operators, "parse_blender_ui", lambda: pytest.fail("Read a disabled import"))
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}


def test_deleted_target_before_apply(scene):
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    request = operators.gui_request(bpy.context)
    job = pipeline.prepare_data(request, modal=True)
    bpy.data.objects.remove(request.holder, do_unlink=True)
    try:
        with pytest.raises(ValueError, match="reload holder"):
            pipeline.apply_import(job)
    finally:
        job.close()


@pytest.mark.parametrize("cancel", [True, False])
def test_modal_worker_cleanup_preserves_ram_holder(scene, monkeypatch, cancel):
    scene.MiN_channelList[1].labelmask = False
    scene.MiN_cache_option = "IN_RAM"
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    previous, = handlers._streams
    holder = scene.MiN_reload
    scene.MiN_cache_option = "PATH"
    closed = []

    def fail():
        raise RuntimeError("export failed")

    worker = SimpleNamespace(poll=lambda: 1, result=fail, progress=lambda: None,
                             close=lambda: closed.append(True))
    monkeypatch.setattr(pipeline, "LocalFileProcess", lambda *a, **k: worker)
    job = pipeline.prepare_data(operators.gui_request(bpy.context), modal=True)
    assert job.worker is worker
    errors = []
    operator = SimpleNamespace(job=job, _timer=None, dataset_model=job.model,
                               report=lambda level, message: errors.append(message))
    for name in ("_cleanup", "_failed", "_remove_timer"):
        setattr(operator, name, getattr(operators.TifLoadOperator, name).__get__(operator))
    event = SimpleNamespace(type="ESC" if cancel else "TIMER")
    assert operators.TifLoadOperator.modal(operator, bpy.context, event) == {"CANCELLED"}
    assert closed == [True]
    assert errors == ([] if cancel else ["export failed"])
    assert scene.MiN_reload == holder and holder["_MiN_cache_option"] == "IN_RAM"
    assert handlers._streams == [previous]


def test_settings_only_offline(scene, monkeypatch):
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    scene.MiN_update_data = False
    scene.MiN_channelList[0].emission = False

    def unexpected(*args, **kwargs):
        pytest.fail("Settings-only reload attempted to access source data or files")

    monkeypatch.setattr("microscopynodes.ui.file_selection.dataset_options", unexpected)
    monkeypatch.setattr(pipeline, "generate_local_files", unexpected)
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    channel = next(iter(Dataset.from_holder(scene.MiN_reload).volume.channels.values()))
    assert not channel.shader.emission


def test_modal_worker_only_exports_missing_channels(scene, monkeypatch):
    import json
    import sys
    from microscopynodes.io.cache.worker import main
    from microscopynodes.importing.progress import set_progress_path

    # Cache only the volume. The second request also needs the label mesh.
    first = operators.gui_request(bpy.context)
    pipeline.generate_local_files(first.model.model_copy(update={"channels": first.model.channels[:1]}))
    request = operators.gui_request(bpy.context)
    grid, mesh = request.model.channels
    original = mesh.data

    def launch(command, **kwargs):
        folder = Path(command[command.index("--job-dir") + 1])
        payload = json.loads((folder / "request.json").read_text())
        assert [item["slot"] for item in payload["channels"]] == [mesh.slot]
        assert payload["channels"][0]["products"] == {"label_mesh": {}}
        with monkeypatch.context() as patch:
            patch.setattr(sys, "argv", command)
            try:
                main()
            finally:
                set_progress_path(None)
        return SimpleNamespace(poll=lambda: 0)

    monkeypatch.setattr("microscopynodes.io.cache.process.subprocess.Popen", launch)
    controller = pipeline.LocalFileProcess
    monkeypatch.setattr(pipeline, "LocalFileProcess", lambda model, **kw:
                        controller(model, "/fake/blender", kw["package_name"]))
    job = pipeline.prepare_data(request, modal=True)
    try:
        assert grid.files_ready and not mesh.files_ready
        assert job.poll(bpy.context)
        assert mesh.data is original and mesh.files_ready
        dataset = pipeline.apply_import(job)
        assert dataset.volume.exists and dataset.labelmask.exists
    finally:
        job.close()


def test_modal_worker_result_consumed_once(scene, monkeypatch):
    request = operators.gui_request(bpy.context)
    export = pipeline.generate_local_files
    calls = []

    def result():
        calls.append("export")
        return export(request.model)

    worker = SimpleNamespace(poll=lambda: 0, result=result, close=lambda: calls.append("close"))
    monkeypatch.setattr(pipeline, "LocalFileProcess", lambda *a, **k: worker)
    job = pipeline.prepare_data(request, modal=True)
    assert not job.ready
    assert job.poll(bpy.context)
    monkeypatch.setattr(pipeline, "generate_local_files", lambda *a, **k: pytest.fail("Second export"))
    try:
        dataset = pipeline.apply_import(job)
        assert dataset.labelmask.object.parent == dataset.holder.object
        with pytest.raises(RuntimeError):
            pipeline.apply_import(job)
    finally:
        job.close()
    assert calls == ["export", "close"]


def test_failed_registration_keeps_previous_stream_and_metadata(scene, monkeypatch):
    scene.MiN_channelList[1].labelmask = False
    scene.MiN_cache_option = "IN_RAM"
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    previous, = handlers._streams
    holder = scene.MiN_reload
    volume = next(iter(Dataset.from_holder(holder).volume.sources.values()))
    applied = volume.applied_settings
    binding = volume.node["_MiN_binding_id"]
    scene.MiN_selected_array_option = "0"
    job = pipeline.prepare_data(operators.gui_request(bpy.context))

    def fail():
        raise RuntimeError("timer unavailable")

    monkeypatch.setattr(handlers, "_ensure_timer", fail)
    try:
        with pytest.raises(RuntimeError, match="timer unavailable"):
            pipeline.apply_import(job)
    finally:
        job.close()
    assert handlers._streams == [previous]
    assert holder["_MiN_stream_id"] == previous.registration
    assert volume.applied_settings == applied
    assert volume.node["_MiN_binding_id"] == binding


@pytest.mark.parametrize("storage", ["PATH", "IN_RAM"])
def test_recipe_prepares_only_new_source(scene, tmp_path, storage, monkeypatch):
    from microscopynodes.io.cache import generate

    scene.MiN_cache_option = storage
    scene.MiN_selected_array_option = "0"
    model = operators.parse_blender_ui()
    model.channels = model.channels[:1]
    dataset = pipeline.run_import(pipeline.build_request(model))
    holder = dataset.holder.object
    tree = dataset.volume.node_group
    first = tree.nodes["IMPORT_ch_id0"]
    first.inputs["Normalized"].default_value = False
    material = dataset.volume.object.data.materials[0]
    shader = material.node_tree.nodes["Add Shaders"]
    original = shader.inputs[0].links[0].from_node
    original.inputs["Emission / Scattering"].default_value = 0.37

    # Both files have a channel zero, with independent cache and shader slots.
    other = tmp_path / "other.tif"
    values = np.zeros((2, 8, 8, 8), dtype="u2")
    values[:, 1:4, 1:4, 1:4] = 50
    tifffile.imwrite(other, values, imagej=True, metadata={"axes": "TZYX"})
    scene.MiN_input_file = str(other)
    scene.MiN_selected_array_option = "0"
    scene.MiN_channelList[0].name = "Second"
    scene.MiN_channelList[0].volume = True
    scene.MiN_channelList[0].surface = scene.MiN_channelList[0].labelmask = False
    source = operators.parse_blender_ui().channels[0]
    source.source.affine[0][3] -= 2
    old_location = holder.location.x
    old_translation = tree.nodes["IMPORT_ch_id0"].inputs["Affine XT"].default_value
    reads = []
    read = handlers.pool.read_sync
    prepare = generate.prepare_channel_files

    def track_read(client, batch):
        reads.extend(plan.level.source["source"] for plan, _, _ in batch)
        return read(client, batch)

    def track_files(channel, **kwargs):
        reads.append(channel.data.source)
        return prepare(channel, **kwargs)

    monkeypatch.setattr(handlers.pool, "read_sync", track_read)
    monkeypatch.setattr(generate, "prepare_channel_files", track_files)
    with min.Dataset.from_holder(holder).volume() as volume:
        added = min.recipes.volume(volume, source.source, shader=source.viz.volume_shader).import_node
    assert reads and set(reads) == {str(other)}
    assert added.channel_index == source.source.ix == 0
    assert added.node["_MiN_source_id"] == "ch_id1"
    assert dataset.holder.object == holder
    assert holder.location.x == pytest.approx(old_location - 2 * holder.scale.x)
    assert tree.nodes["IMPORT_ch_id0"].inputs["Affine XT"].default_value == pytest.approx(old_translation + 2)
    assert tree.nodes["IMPORT_ch_id0"] == first and not first.inputs["Normalized"].default_value
    assert tree.nodes["IMPORT_ch_id1"].inputs["original_path"].default_value == str(other)
    assert dataset.volume.channels["Second"].import_node.node == added.node
    assert dataset.volume.object.data.materials[0] == material
    assert shader.inputs[0].links[0].from_node == original
    assert original.inputs["Emission / Scattering"].default_value == pytest.approx(0.37)
    assert shader.inputs[1].is_linked
    if storage == "IN_RAM":
        stream, = handlers._streams
        assert len(stream.channels) == 2
        assert stream.channels[1].vertex_offset > 0
        assert set(handlers.pool.limits[stream.registration]) == {0, 1}
        scene.frame_set(0)
        scene.frame_set(1)
        assert all(ch.key[0] == 1 for ch in stream.channels)
    else:
        assert Path(added.node.inputs["cache_dir"].default_value).is_dir()
    with dataset.volume() as volume:
        duplicate = min.recipes.volume(volume, source.source).import_node
    assert duplicate.node.label == "Second_001" and source.name == "Second"
    assert dataset.volume.sources[duplicate.node.label].node == duplicate.node
    assert dataset.volume.channels[duplicate.node.label].shader_slot != dataset.volume.channels["Second"].shader_slot


def test_enable_disabled_channel_with_modal_export(scene, monkeypatch):
    from microscopynodes.io.cache.generate import generate_local_files

    scene.MiN_channelList[1].labelmask = False
    dataset = pipeline.run_import(operators.gui_request(bpy.context))
    first = dataset.volume.node_group.nodes["IMPORT_ch_id0"]
    scene.MiN_channelList[1].labelmask = True
    request = pipeline.build_request(operators.parse_blender_ui(), holder=dataset.holder.object)

    def start_worker(model, **kwargs):
        assert [ch.data.ix for ch in model.channels] == [1]
        return SimpleNamespace(poll=lambda: 0, result=lambda: generate_local_files(model),
                               close=lambda: None)

    monkeypatch.setattr(pipeline, "LocalFileProcess", start_worker)
    job = pipeline.prepare_data(request, modal=True)
    assert job.worker is not None
    try:
        assert job.poll(bpy.context)
        pipeline.apply_import(job, dataset=dataset)
    finally:
        job.close()
    assert len(dataset.volume.sources) == len(dataset.labelmask.sources) == 1
    assert dataset.volume.node_group.nodes["IMPORT_ch_id0"] == first
    assert dataset.labelmask.node_group.nodes["IMPORT_ch_id1"].inputs["Holder"].default_value == dataset.holder.object


def test_duplicate_gui_names(scene):
    from microscopynodes.ui.channels import update_channel_name

    first, second = scene.MiN_channelList
    first.name = second.name = "DNA"
    update_channel_name(second, bpy.context)
    assert second.name == "DNA_001"
    assert [ch.name for ch in operators.gui_request(bpy.context).visualization] == ["DNA", "DNA_001"]


def test_data_products_shared_by_default_builders(scene, monkeypatch):
    from microscopynodes.io.cache.volume import VolumeIO

    request = operators.gui_request(bpy.context)
    grid, labels = request.model.channels
    assert set(grid.products) == {"grid"}
    assert set(labels.products) == {"label_mesh"}
    assert request.visualization[0].volume and request.visualization[0].surface
    payload = request.model.model_dump_json()
    for key in ("viz", "volume", "surface", "labelmask", "cmap", "emission"):
        assert f'"{key}"' not in payload

    exported = []
    original = VolumeIO.make_local_files

    def track_export(self, item):
        exported.append(item.identifier)
        return original(self, item)

    monkeypatch.setattr(VolumeIO, "make_local_files", track_export)
    ds = pipeline.run_import(request)
    assert exported == [grid.identifier]
    name = request.visualization[0].name
    assert ds.volume.channels[name].import_node.path == ds.surface.channels[name].import_node.path
    assert ds.volume.sources[grid.name].node != ds.surface.sources[grid.name].node


def test_surface_and_volume_request_same_grid(scene):
    model = operators.parse_blender_ui()
    channel = model.channels[0]
    channel.viz.surface, channel.viz.volume = True, False
    surface = pipeline.build_request(model)
    channel.viz.surface, channel.viz.volume = False, True
    channel.viz.emission = False
    channel.viz.surf_resolution = 2
    volume = pipeline.build_request(model)
    assert surface.model.model_dump_json() == volume.model.model_dump_json()
    assert surface.visualization[0].surface and not volume.visualization[0].surface
    channel.viz.labelmask = True
    assert set(pipeline.build_request(model).model.channels[0].products) == {"grid", "label_mesh"}


def test_label_panel_options(scene):
    from microscopynodes.ui.labelmask import draw_label_settings

    class Panel:
        def column(self, **kwargs):
            return self

        def prop(self, owner, prop, **kwargs):
            drawn.append(prop)

        def label(self, **kwargs):
            pass

    panel = Panel()
    drawn = []
    scene.MiN_channelList[1].labelmask = False
    draw_label_settings(panel, scene, True)
    assert not drawn
    scene.MiN_channelList[0].labelmask = scene.MiN_channelList[1].labelmask = True
    scene.MiN_label_mesher = "openvdb"
    draw_label_settings(panel, scene, False)
    assert not panel.enabled and drawn == ["MiN_label_mesher", "MiN_label_adaptivity"]
    drawn.clear()
    scene.MiN_label_mesher = "zmesh"
    scene.MiN_label_reduction_factor = 0
    draw_label_settings(panel, scene, True)
    assert panel.enabled and drawn == ["MiN_label_mesher", "MiN_label_reduction_factor"]
    drawn.clear()
    scene.MiN_label_reduction_factor = 4
    draw_label_settings(panel, scene, True)
    assert drawn[-1] == "MiN_label_max_error"
    scene.MiN_label_mesher = "auto"
    scene.MiN_label_reduction_factor = 0


def test_gui_label_parameters_and_reload(scene):
    scene.MiN_cache_option = "IN_RAM"
    scene.MiN_label_mesher = "openvdb"
    scene.MiN_label_adaptivity = .25
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    ds = Dataset.from_holder(scene.MiN_reload)
    mask, = ds.labelmask.sources.values()
    assert mask.is_ram and mask.applied_settings.mesh_parameters == {"adaptivity": .25}
    helper = mask.node.inputs["Holder"].default_value.data
    scene.MiN_update_data = False
    scene.MiN_label_mesher = "zmesh"
    scene.MiN_label_reduction_factor = 4
    scene.MiN_label_max_error = 1.5
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    assert mask.node.inputs["Holder"].default_value.data == helper
    scene.MiN_update_data = True
    scene.MiN_update_settings = False
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    assert mask.applied_settings.mesh_parameters == {"reduction_factor": 4, "max_error": 1.5}
    assert mask.applied_settings.mesher == "zmesh"
    assert mask.requested_settings == mask.applied_settings
    scene.MiN_reload = None
    scene.MiN_label_reduction_factor = 0
    scene.MiN_reload = ds.holder.object
    assert scene.MiN_label_reduction_factor == 4
    scene.MiN_label_mesher = "auto"
    scene.MiN_label_reduction_factor = 0
    scene.MiN_label_adaptivity = scene.MiN_label_max_error = 0
