"""Native RAM preview selection, modal attachment and live refinement."""
import bpy
import dask.array as da
import numpy as np
import pytest
import zarr

from microscopynodes.importing import pipeline
from microscopynodes.io.metadata import calibrated_data
from microscopynodes.io.readers.zarr import RemoteStore, ZarrLoader
from microscopynodes.streaming import handlers
from microscopynodes.streaming.multiscale import Frustum, Level, plan_dynamic, plan_preview, plan_refinement, plan_view
from microscopynodes.ui.preferences import addon_preferences

REMOTE = "https://example.invalid/thin.zarr"
BUDGET = 64 << 20


@pytest.mark.parametrize("channel", [0, 1], ids=["volume", "labels"])
def test_grouped_remote_pyramid(tmp_path, monkeypatch, channel):
    # Dino-like storage. Only write metadata, with a ragged final group of Z slices.
    path = tmp_path / "thin.zarr"
    group = zarr.open_group(path, mode="w", zarr_format=2)
    shapes = [(231, 356, 378), (116, 178, 189), (58, 89, 95)]
    for i, shape in enumerate(shapes, 2):
        group.create_array(f"s{i}", shape=(7, *shape), chunks=(64, 1, 64, 64), dtype="u2")
    group = zarr.open_group(RemoteStore.from_url(path.as_uri(), read_only=True), mode="r")
    options = [dict(array=group[f"s{i}"], path=f"s{i}", identifier=i,
                    affine=np.diag([2.**i]*3 + [1.]).tolist()) for i in range(2, 5)]
    metadata = dict(options=options, axes_order="czyx", unit=1e-9, ch_names=list("ABCDEFG"))

    async def unexpected(*args, **kwargs):
        pytest.fail("Planning fetched data")

    monkeypatch.setattr(RemoteStore, "get", unexpected)
    sources = [calibrated_data(level.sources[channel])
               for level in ZarrLoader().native_options(REMOTE, metadata=metadata)]
    assert "_storage_chunks" not in sources[0].model_dump()
    levels = [Level.from_channel(source, sources[0]) for source in sources]
    target = plan_dynamic(levels, None, BUDGET)
    assert len(target.blocks) == 1044
    assert target.estimated_reads == 8316
    assert target.sample_bytes == 231 * 356 * 378 * 2
    assert plan_view(levels[1:], None, BUDGET).estimated_reads == 1044
    preview = plan_preview(levels, None, BUDGET, target=target)
    assert preview.level.name == "s4"
    assert preview.estimated_reads == 232
    step = plan_refinement(levels, None, BUDGET, resident_step=preview.level.step, target=target)
    assert step.level.name == "s3" and step.intermediate
    assert plan_refinement(levels, None, BUDGET, resident_step=step.level.step, target=target) is target
    assert preview.level.source["channel"] == channel
    assert target.level.name == "s2"
    for mib, name, overview in [(8, "s3", "s4"), (1, "s4", None)]:
        budget = mib << 20
        selected = plan_dynamic(levels, None, budget)
        assert selected.level.name == name
        candidate = plan_preview(levels, None, budget, target=selected)
        assert (candidate.level.name if candidate else None) == overview
    assert plan_preview(levels, None, BUDGET, target=target, rejected={("s4", (1,)*3)}) is None

    # A narrow view includes only the last ragged block on each axis.
    clip = np.eye(4)
    clip[:3, 3] = [-375, -353, -229]
    view = Frustum(clip)
    small = plan_dynamic(levels, view, BUDGET)
    assert small.estimated_reads == 7
    assert plan_preview(levels, view, BUDGET, target=small) is None


def test_local_preview_uses_view_and_skips_generated_scales():
    levels = [Level(str(i), da.empty((512 >> i,)*3, chunks=32, dtype="u2"),
                    (2**i,)*3, (0,)*3, 32**3*2, axes="xyz") for i in range(4)]
    clip = np.diag([1/100]*3 + [1.])
    clip[:3, 3] = -3.
    view = Frustum(clip)
    target = plan_dynamic(levels, view, BUDGET)
    assert target.level is levels[0]
    expected = plan_view(levels[1:], view, BUDGET)
    assert plan_preview(levels, view, BUDGET, target=target) == expected
    assert min(expected.lo) > 0
    # A full overview must also fit the preview byte cap.
    full = plan_dynamic(levels, None, 256 << 20)
    overview = plan_preview(levels, None, 256 << 20, target=full)
    assert overview.level is levels[2]
    assert overview.sample_bytes == 128**3 * 2
    assert plan_preview([levels[0], levels[0].sampled((4,)*3)], view, BUDGET, target=target) is None
    assert plan_preview(levels[:1], view, BUDGET, target=target) is None
    generated = plan_dynamic(levels, None, 4096)
    assert generated.level.stride != (1,)*3
    assert plan_preview(levels, None, 4096, target=generated) is None
    clip[:3, 3] = 4.
    offscreen = Frustum(clip)
    assert plan_dynamic(levels, offscreen, BUDGET) is None
    assert plan_preview(levels, offscreen, BUDGET, target=None) is None


@pytest.mark.parametrize("reads, eligible", [(1024, True), (1023, False)])
def test_remote_unknown_layout_requires_fourfold_improvement(reads, eligible):
    levels = [Level(str(step), da.empty((size, 1, 1), chunks=1, dtype="u1"),
                    (step, 1, 1), (0,)*3, 1, source={"source": REMOTE}, axes="xyz")
              for step, size in [(1, reads), (4, 256)]]
    target = plan_dynamic(levels, None, reads)
    assert target.estimated_reads == reads
    preview = plan_preview(levels, None, reads, target=target)
    assert (preview is not None) == eligible


@pytest.fixture
def interactive_request(tmp_path, monkeypatch, request):
    from types import SimpleNamespace
    from microscopynodes.streaming import dataset, multiscale
    from microscopynodes.ui.operators import gui_request
    from .test_ram_label_pyramids import pyramid

    # A clean scene also isolates save/reopen, restart and history checks.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene, prefs = bpy.context.scene, addon_preferences()
    scene.MiN_cache_option = "IN_RAM"
    scene.MiN_cache_path = str(tmp_path)
    monkeypatch.setattr(prefs, "ram_view", "NONE")
    # Keep real Blender nodes, a real reader process and a small four-level pyramid.
    # Drive the GUI timer manually in background pytest.
    app = SimpleNamespace(background=False, handlers=bpy.app.handlers, timers=bpy.app.timers,
                          is_job_running=bpy.app.is_job_running)
    ui = SimpleNamespace(app=app, context=bpy.context, data=bpy.data, path=bpy.path)
    monkeypatch.setattr(dataset, "bpy", ui)
    monkeypatch.setattr(pipeline, "bpy", ui)
    monkeypatch.setattr(handlers, "bpy", ui)
    monkeypatch.setattr(handlers, "_ensure_timer", lambda: None)
    monkeypatch.setattr(multiscale, "_PREVIEW_BYTES", 128 << 10)
    monkeypatch.setattr(prefs, "ram_limit_mib", 16)
    path = pyramid(tmp_path / "interactive.zarr", "u1")
    # The overview misses the bright signal and has a different distribution.
    group = zarr.open_group(path, mode="r+")
    group["s0"][0] = np.broadcast_to(np.array([0, 10, 40, 80, 120, 240], "u1"), (96, 96, 16, 6)).reshape((96,)*3)
    if getattr(request, "param", None) == "pan":
        group.create_array("s0", data=group["s0"][:], chunks=(1, 96, 96, 24), overwrite=True)
    scales = group.attrs["multiscales"]
    for i, size in [(2, 24), (3, 12)]:
        data = np.zeros((2, size, size, size), dtype="u1")
        data[:, size//4:3*size//4, size//4:3*size//4, size//4:3*size//4] = 5 - i
        group.create_array(f"s{i}", data=data, chunks=data.shape)
        scales[0]["datasets"].append(dict(path=f"s{i}", coordinateTransformations=[
            dict(type="scale", scale=[1, *([2**i] * 3)])]))
    if getattr(request, "param", None) == "time":
        scene.frame_set(0)
        scales[0]["axes"].insert(0, dict(name="t", type="time", unit="second"))
        for item in scales[0]["datasets"]:
            name = item["path"]
            data = group[name][:]
            frames = np.stack([data, data, data])
            for t, frame in enumerate(frames):
                frame[1][frame[1] > 0] = 10 + t
            group.create_array(name, data=frames, chunks=(1, *data.shape), overwrite=True)
            item["coordinateTransformations"][0]["scale"].insert(0, 1)
    group.attrs["multiscales"] = scales
    scene.MiN_input_file = str(path)
    scene.MiN_selected_array_option = "DYNAMIC"
    for ch in scene.MiN_channelList:
        ch.volume = ch.surface = ch.ix == 0
        ch.labelmask = ch.ix == 1
    try:
        yield gui_request(bpy.context)
    finally:
        handlers.stop_streams()


def wait_until(done):
    import time
    deadline = time.monotonic() + 30
    while not done():
        assert time.monotonic() < deadline
        time.sleep(.005)


def attach_preview(request):
    job = pipeline.prepare_data(request, modal=True)
    stream = job.stream
    try:
        wait_until(lambda: job.poll(bpy.context))
        assert not handlers._streams and all(c.preview for c in stream.channels)
        ds = pipeline.apply_import(job)
    finally:
        job.close()
    return ds, stream


def test_preview_attachment_and_refinement(interactive_request, monkeypatch):
    from microscopynodes.streaming import dataset

    scene = bpy.context.scene
    commits = []
    pack = dataset.pack_samples

    def track(holder, channels, offline):
        commits.append([c.key[1] for c in channels])
        pack(holder, channels, offline)

    monkeypatch.setattr(dataset, "pack_samples", track)
    ds, stream = attach_preview(interactive_request)
    assert commits == [["s1", "s1"]]
    grid, mask = stream.channels
    assert len(grid.nodes) == 2
    assert grid.nodes[0].inputs["Size X"].default_value == 48
    assert tuple(mask.nodes[0].inputs["Voxel Size"].default_value) == (2.,)*3
    assert ds.holder.object.data.polygons
    scene.MiN_reload = ds.holder.object

    def refined():
        handlers._poll()
        if len(commits) == 1:
            assert "Showing preview · s1" in scene.MiN_ram_status
            assert "Loading target · s0" in scene.MiN_ram_status
            assert "Final" not in scene.MiN_ram_status
            assert grid.key[1] == mask.key[1] == "s1"
            return False
        return True

    wait_until(refined)
    assert commits == [["s1", "s1"], ["s0", "s0"]]
    assert all(n.inputs["Size X"].default_value == 96 for n in grid.nodes)
    assert tuple(mask.nodes[0].inputs["Voxel Size"].default_value) == (1.,)*3
    assert all(c.mode == "Multiscale" and not c.error for c in stream.channels)
    assert "s1" not in scene.MiN_ram_status
    assert "Final · s0" in scene.MiN_ram_status


@pytest.mark.parametrize("mode", ["synchronous", "background", "fixed", "single"])
def test_direct_target(interactive_request, mode, monkeypatch):
    if mode == "background":
        monkeypatch.setattr(pipeline.bpy.app, "background", True)
    elif mode == "single":
        monkeypatch.setattr(addon_preferences(), "ram_loading", "SINGLE")
        assert interactive_request.model.dynamic_scale
    elif mode == "fixed":
        interactive_request.model.dynamic_scale = False
    job = pipeline.prepare_data(interactive_request, modal=mode != "synchronous")
    try:
        if mode == "single":
            assert job.stream.loading_status().startswith("Loading target · s0")
        wait_until(lambda: job.poll(bpy.context))
        assert all(c.key[1] == "s0" and not c.preview for c in job.stream.channels)
    finally:
        job.close()


def test_failed_mesh_retains_entire_preview(interactive_request, monkeypatch):
    ds, stream = attach_preview(interactive_request)
    original = ds.holder.object.data
    grid, mask = stream.channels
    receive = stream.receive_mesh
    failures = []

    def fail_mesh(job, result):
        failures.append(job)
        receive(job, RuntimeError("test refinement failure"))

    monkeypatch.setattr(stream, "receive_mesh", fail_mesh)

    def failed():
        handlers._poll()
        return mask.error and not grid.pending

    wait_until(failed)
    for _ in range(5):
        handlers._poll()
    assert "test refinement failure" in bpy.context.scene.MiN_progress_str
    assert len(failures) == 1
    assert "Final" not in stream.loading_status()
    assert stream.loading_status(grid).startswith("Showing · s1")
    assert ds.holder.object.data == original
    assert grid.key[1] == mask.key[1] == "s1"
    assert grid.nodes[0].inputs["Size X"].default_value == 48
    assert all(c.pending is None and c.staged_result is None for c in stream.channels)


def test_preview_becomes_target_when_budget_changes(interactive_request, monkeypatch):

    ds, stream = attach_preview(interactive_request)
    original = ds.holder.object.data
    assert all(c.pending[2].level.name == "s0" for c in stream.channels)
    monkeypatch.setattr(addon_preferences(), "ram_limit_mib", 1)
    handlers._poll()
    assert ds.holder.object.data == original
    assert all(c.key[1] == "s1" and c.pending is None and not c.preview for c in stream.channels)
    assert all("preview" not in c.scale_label for c in stream.channels)


def test_include_change_during_refinement(interactive_request):
    from microscopynodes.importing import reload

    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    name = reload.bundle_input(ds.labelmask, mask.channel).name
    ds.labelmask.channels[name].inputs["Include"].value = False
    ds.labelmask.object.update_tag()

    def finished():
        handlers._poll()
        return not any(c.preview for c in stream.channels)

    wait_until(finished)
    assert grid.key[1] == "s0" and mask.key == ()
    assert not ds.holder.object.data.polygons
    assert not grid.error and not mask.error


def test_modal_replacement_skips_preview(interactive_request):
    from microscopynodes.ui.operators import gui_request

    ds, stream = attach_preview(interactive_request)
    scene = bpy.context.scene
    scene.MiN_reload = ds.holder.object
    scene.MiN_update_data = True
    request = gui_request(bpy.context)
    assert request.holder == stream.holder and request.model.dynamic_scale
    job = pipeline.prepare_data(request, modal=True)

    def ready():
        # Both registered streams and the modal import get timer events.
        handlers._poll()
        return job.poll(bpy.context)

    try:
        wait_until(ready)
        assert all(c.key[1] == "s0" and not c.preview for c in job.stream.channels)
    finally:
        job.close()


def finish_refinement(stream):
    def done():
        handlers._poll()
        assert not any(c.error for c in stream.channels)
        return all(not c.preview and c.refine is None for c in stream.channels)
    wait_until(done)


def test_target_calibration(interactive_request):
    import databpy as db

    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    assert grid.scale == 7
    volume = next(iter(ds.volume.channels.values()))
    threshold = next(iter(ds.surface.channels.values())).inputs["Threshold"]
    initial = threshold.value, volume.shader.contrast_limits, volume.shader.alpha_limits
    histogram = volume.shader._node("Histogram")
    original = [tuple(p.location) for p in histogram.mapping.curves[0].points]
    node = volume._raw_import
    node.inputs["Normalized"].default_value = False
    finish_refinement(stream)
    meta = grid.channel.products["grid"].metadata
    assert grid.scale == meta["data_max"] == 240
    assert meta["threshold"] != pytest.approx(initial[0])
    assert (threshold.value, volume.shader.contrast_limits, volume.shader.alpha_limits) == initial
    assert volume.shader._node("Histogram") == histogram
    assert original != [tuple(p.location) for p in histogram.mapping.curves[0].points]
    assert not node.inputs["Normalized"].default_value
    for n in grid.nodes:
        assert n.inputs["VDB Minimum"].default_value == pytest.approx(meta["vdb_min"])
        assert n.inputs["VDB Maximum"].default_value == pytest.approx(meta["vdb_max"])
        assert n.inputs["Original Maximum"].default_value == 240
    offset = node.inputs["Vertex Offset"].default_value * 3
    packed = db.named_attribute(stream.holder, "position").ravel()[offset:offset+96**3]
    np.testing.assert_allclose(np.unique(packed) * 240, [0, 10, 40, 80, 120, 240])
    assert mask.key[1] == "s0"


@pytest.mark.parametrize("explicit", [True, False])
def test_keep_manual_values(interactive_request, explicit):
    if explicit:
        viz = interactive_request.visualization[0]
        viz.iso_threshold = .21
        viz.contrast_limits = (.15, .81)
    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    branch = next(iter(ds.volume.channels.values())).shader
    threshold = next(iter(ds.surface.channels.values())).inputs["Threshold"]
    if not explicit:
        branch.contrast_limits = [(0., .1), (.37, .82), (.91, .98)]
        threshold.value = .61
    branch.colormap = "viridis"
    branch.opacity = .44
    branch.emission = False
    alpha = branch.alpha_limits
    colors = [tuple(e.color) for e in branch.color_lut.color_ramp.elements]
    before = branch.contrast_limits, threshold.value, branch.opacity, branch.emission
    finish_refinement(stream)
    assert before == (branch.contrast_limits, threshold.value, branch.opacity, branch.emission)
    assert colors == [tuple(e.color) for e in branch.color_lut.color_ramp.elements]
    assert branch.alpha_limits == alpha


def test_edits_between_target_and_full_histogram(interactive_request):
    ds, stream = attach_preview(interactive_request)
    grid, _ = stream.channels
    branch = next(iter(ds.volume.channels.values())).shader
    threshold = next(iter(ds.surface.channels.values())).inputs["Threshold"]
    original = threshold.value
    threshold.keyframe_insert(frame=1)
    ramp = branch.alpha_ramp.color_ramp
    ramp.elements.new(.47)
    ramp.interpolation = "CONSTANT"
    alpha = [(e.position, tuple(e.color)) for e in ramp.elements]
    tree = branch.node_tree
    link = tree.links.new(tree.nodes.new("ShaderNodeValue").outputs[0], branch.contrast.inputs[0])
    contrast = branch.contrast_limits
    wait_until(lambda: handlers._poll() and not grid.preview)
    assert grid.refine is not None
    assert threshold.value == original
    assert branch.contrast_limits == contrast
    assert branch.contrast.inputs[0].links[0] == link
    display = branch._node("Histogram")
    display.label = "My histogram"
    finish_refinement(stream)
    assert grid.channel.products["grid"].metadata["histogram"].sum() == 96**3 * 5 // 6
    assert branch._node("Histogram") == display and display.label == "My histogram"
    assert branch.contrast_limits == contrast and threshold.value == original
    assert ramp.interpolation == "CONSTANT"
    assert alpha == [(e.position, tuple(e.color)) for e in ramp.elements]


def test_late_ramp_edit_and_driver(interactive_request):
    ds, stream = attach_preview(interactive_request)
    grid, _ = stream.channels
    branch = next(iter(ds.volume.channels.values())).shader
    alpha = branch.alpha_ramp.color_ramp.elements[0]
    before = alpha.position
    alpha.driver_add("position").driver.expression = str(before)
    wait_until(lambda: handlers._poll() and not grid.preview)
    assert grid.refine is not None
    branch.contrast_limits = (.24, .72)
    latest = branch.contrast_limits
    finish_refinement(stream)
    assert branch.contrast_limits == latest
    assert alpha.position == before


@pytest.mark.parametrize("change", ["none", "budget", "synchronous", "single"])
def test_progressive_native_steps(interactive_request, monkeypatch, change):
    from microscopynodes.streaming import multiscale

    monkeypatch.setattr(multiscale, "_PREVIEW_BYTES", 2048)
    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    shader = next(iter(ds.volume.channels.values())).shader
    threshold = next(iter(ds.surface.channels.values())).inputs["Threshold"]
    shader.contrast_limits = (.15, .66)
    settings = shader.contrast_limits, shader.alpha_limits, threshold.value
    seen = []

    def step():
        assert not grid.error and not mask.error
        assert grid.key[1] == mask.key[1]
        assert settings == (shader.contrast_limits, shader.alpha_limits, threshold.value)
        level = grid.key[1]
        if not seen or seen[-1] != level:
            seen.append(level)
            assert grid.scale == {"s3": 2, "s2": 3, "s1": 7, "s0": 240}[level]
            assert grid.nodes[0].inputs["Original Maximum"].default_value == grid.scale
            assert tuple(mask.nodes[0].inputs["Voxel Size"].default_value) == (2**int(level[1]),)*3
            if level == "s3" and change == "single":
                assert addon_preferences().ram_loading == "PROGRESSIVE"
                monkeypatch.setattr(addon_preferences(), "ram_loading", "SINGLE")
            if level == "s2" and change == "budget":
                monkeypatch.setattr(addon_preferences(), "ram_limit_mib", 1)
        if not grid.preview and not mask.preview:
            return True
        if change == "synchronous":
            stream.refresh(interactive=False)
        else:
            handlers._poll()
        return False

    wait_until(step)
    assert seen == {"none": ["s3", "s2", "s1", "s0"], "budget": ["s3", "s2", "s1"],
                    "synchronous": ["s3", "s0"], "single": ["s3", "s0"]}[change]
    finish_refinement(stream)


def test_intermediate_mesh_limit_keeps_safe_level(interactive_request, monkeypatch):
    from microscopynodes.io.mesh_safety import MeshComplexityExceeded
    from microscopynodes.streaming import multiscale

    monkeypatch.setattr(multiscale, "_PREVIEW_BYTES", 2048)
    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    attempts = []

    def too_complex(job):
        attempts.append(job.consumers[0][1][2].level.name)
        raise MeshComplexityExceeded("test safety limit")

    monkeypatch.setattr(handlers.pool, "_dispatch_mesh", too_complex)
    finish_refinement(stream)
    assert attempts == ["s2"]
    assert grid.key[1] == "s0" and mask.key[1] == "s3"
    assert ds.holder.object.data.polygons
    assert "mesh safety limit" in mask.scale_label


def test_cancel_before_preview(interactive_request):
    before = set(bpy.context.scene.objects)
    job = pipeline.prepare_data(interactive_request, modal=True)
    stream = job.stream
    try:
        assert all(c.preview for c in stream.channels)
        assert not job.ready
    finally:
        job.close()
    assert not handlers._streams and set(bpy.context.scene.objects) == before
    assert not handlers.pool.tickets and not handlers.pool.mesh_queue
    assert handlers.pool.reader.process is None


def test_preview_offline_reopen_and_restart(interactive_request, tmp_path):
    from pathlib import Path
    from microscopynodes import Dataset

    ds, stream = attach_preview(interactive_request)
    holder = ds.holder.object
    name = holder.name
    counts = len(holder.data.vertices), len(holder.data.polygons)
    path = Path(stream.channels[0].channel.data.source)
    blend = str(tmp_path / "preview.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend, copy=True, relative_remap=False)
    offline = path.rename(tmp_path / "offline.zarr")
    bpy.ops.wm.open_mainfile(filepath=blend, load_ui=False)
    restored = Dataset.from_holder(bpy.data.objects[name])
    holder = restored.holder.object
    assert not handlers._streams and handlers.pool.reader.process is None
    assert (len(holder.data.vertices), len(holder.data.polygons)) == counts
    node = next(iter(restored.volume.sources.values())).node
    assert node.inputs["Size X"].default_value == 48
    assert node.inputs["Original Maximum"].default_value == 7
    offline.rename(path)
    assert not handlers.restart_reader()
    resumed = handlers.stream_for_holder(holder)
    wait_until(lambda: handlers._poll() and all(c.key for c in resumed.channels))
    assert len(resumed.channels) == 2 and all(c.key[1] == "s0" for c in resumed.channels)
    assert node.inputs["Size X"].default_value == 96
    assert node.inputs["Original Maximum"].default_value == 240


def test_preview_undo_redo_and_delete(interactive_request):
    ds, stream = attach_preview(interactive_request)
    bpy.ops.ed.undo_push(message="Preview")
    ds.holder.object.location.x += 1
    bpy.ops.ed.undo_push(message="Moved")
    for operation in (bpy.ops.ed.undo, bpy.ops.ed.redo):
        assert operation() == {"FINISHED"}
        wait_until(lambda: handlers._poll() and all(c.key for c in stream.channels))
        assert all(c.key[1] == "s0" and not c.error for c in stream.channels)
        assert stream.channels[0].nodes[0].inputs["Original Maximum"].default_value == 240
    bpy.data.objects.remove(stream.holder, do_unlink=True)
    assert handlers._poll() is None
    assert not handlers.pool.tickets and not handlers.pool.mesh_queue


def test_render_during_preview(interactive_request, monkeypatch):
    from microscopynodes.streaming import multiscale

    monkeypatch.setattr(multiscale, "_PREVIEW_BYTES", 2048)
    scene = bpy.context.scene
    scene.camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(scene.camera)
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.render.resolution_x = scene.render.resolution_y = 16
    _, stream = attach_preview(interactive_request)
    assert all(c.pending[2].level.name == "s2" for c in stream.channels)
    rendered = []

    def capture(*_):
        rendered.append([(c.key[1], c.preview, c.pending) for c in stream.channels])

    bpy.app.handlers.render_post.append(capture)
    try:
        bpy.ops.render.render()
    finally:
        bpy.app.handlers.render_post.remove(capture)
    assert rendered == [[("s0", False, None)] * 2]
    assert stream.channels[0].nodes[0].inputs["Original Maximum"].default_value == 240


def test_replace_source_during_preview(interactive_request):
    ds, previous = attach_preview(interactive_request)
    volume = next(iter(ds.volume.sources.values()))
    volume.update_source(np.full((8, 8, 8), 33, "u1"), axes_order="zyx")
    current = handlers.stream_for_holder(ds.holder.object)
    assert previous not in handlers._streams and previous not in handlers.pool.tickets
    assert volume.node.inputs["Size X"].default_value == 8
    assert volume.node.inputs["Original Maximum"].default_value == 33
    surface = next(iter(ds.surface.sources.values()))
    assert surface.node.inputs["Size X"].default_value == 96
    assert surface.node.inputs["Original Maximum"].default_value == 240
    finish_refinement(current)
    assert volume.node.inputs["Original Maximum"].default_value == 33


def test_mixed_storage_preview(interactive_request, tmp_path):
    from microscopynodes.io.cache.generate import channel_cache_path, prepare_channel_files

    grid, _ = interactive_request.model.channels
    grid.cache_option = "PATH"
    grid.cache_root = str(tmp_path)
    grid.cache_path = channel_cache_path("PATH", grid.cache_root, grid.data.source)
    prepare_channel_files(grid)
    ds, stream = attach_preview(interactive_request)
    mask, = stream.channels
    assert mask.product == "label_mesh" and mask.key[1] == "s1"
    volume = next(iter(ds.volume.sources.values()))
    files = list(tmp_path.rglob("*.vdb"))
    assert files and volume.cache_option == "PATH"
    timestamps = [p.stat().st_mtime_ns for p in files]
    finish_refinement(stream)
    assert mask.key[1] == "s0"
    assert volume.cache_option == "PATH" and volume.node.inputs["Holder"].default_value == stream.holder
    assert timestamps == [p.stat().st_mtime_ns for p in files]


def test_two_holders_independent_targets(interactive_request, tmp_path, monkeypatch):
    from microscopynodes import SourceModel
    from microscopynodes.ui.operators import gui_request
    from .test_ram_label_pyramids import pyramid

    monkeypatch.setattr(addon_preferences(), "ram_limit_mib", 4)
    monkeypatch.setattr("microscopynodes.streaming.multiscale._PREVIEW_BYTES", 216 << 10)
    wider = pyramid(tmp_path / "wide.zarr", "u2")
    interactive_request.model.channels[1].data = SourceModel.from_file(wider, channel=1)
    _, first = attach_preview(interactive_request)
    bpy.context.scene.MiN_reload = None
    job = pipeline.prepare_data(gui_request(bpy.context), modal=True)
    second = job.stream

    def ready():
        handlers._poll()
        return job.poll(bpy.context)

    try:
        wait_until(ready)
        pipeline.apply_import(job)
    finally:
        job.close()
    finish_refinement(second)
    wait_until(lambda: handlers._poll() and not any(c.pending for c in first.channels))
    assert first.holder != second.holder
    assert first.last_budget == second.last_budget == 1 << 20
    assert [c.key[1] for c in first.channels] == ["s0", "s1"]
    assert [c.key[1] for c in second.channels] == ["s0", "s0"]
    assert all(not c.error for s in (first, second) for c in s.channels)


def test_failed_grid_read_stops_refinement(interactive_request, monkeypatch):
    ds, stream = attach_preview(interactive_request)
    original = ds.holder.object.data
    failures = []

    def fail(client):
        failures.append(client)
        raise RuntimeError("grid unavailable")

    monkeypatch.setattr(handlers.pool, "poll", fail)
    for _ in range(5):
        handlers._poll()
    assert failures == [stream]
    assert "grid unavailable" in bpy.context.scene.MiN_progress_str
    assert ds.holder.object.data == original
    assert all(c.key[1] == "s1" and c.pending is None and c.staged_result is None for c in stream.channels)


def test_navigation_supersedes_staged_grid(interactive_request, monkeypatch):
    from mathutils import Matrix
    from microscopynodes.streaming import viewport

    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    wait_until(lambda: handlers._poll() and grid.staged_result is not None)
    old = mask.pending
    assert old is not None
    monkeypatch.setattr(addon_preferences(), "ram_view", "AUTO")
    monkeypatch.setattr(viewport, "_viewport_projection", lambda _: Matrix.Translation((1e6, 0, 0)))
    wait_until(lambda: handlers._poll() and all(c.key == () for c in stream.channels))
    assert not ds.holder.object.data.polygons and grid.staged_result is None
    assert mask.pending is not old and not grid.error and not mask.error
    monkeypatch.setattr(addon_preferences(), "ram_view", "NONE")
    wait_until(lambda: handlers._poll() and all(c.key for c in stream.channels))
    assert grid.key[1] == mask.key[1] == "s0"
    assert ds.holder.object.data.polygons


@pytest.mark.parametrize("interactive_request", ["pan"], indirect=True)
@pytest.mark.parametrize("mode", ["PROGRESSIVE", "SINGLE", "switch", "sync", "slice"])
def test_pan_loading_mode(interactive_request, monkeypatch, mode):
    from mathutils import Matrix
    from microscopynodes.nodes.geometry import affine
    from microscopynodes.streaming import dataset, viewport

    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    wait_until(lambda: handlers._poll() and not grid.preview)
    bpy.context.view_layer.update()
    world = ds.volume.object.matrix_world @ Matrix(affine.read(grid.nodes[0]))

    def pan(x):
        return Matrix.Diagonal((1/19, 1/60, 1/60, 1)) @ Matrix.Translation((-x, -48, -48)) @ world.inverted()

    prefs = addon_preferences()
    monkeypatch.setattr(prefs, "ram_view", "AUTO")
    monkeypatch.setattr(prefs, "ram_loading", "SINGLE" if mode == "SINGLE" else "PROGRESSIVE")
    projection = pan(24)
    monkeypatch.setattr(viewport, "_viewport_projection", lambda _: projection)
    wait_until(lambda: stream.refresh(interactive=False))
    assert len(grid.key[2]) == 2
    shader = next(iter(ds.volume.channels.values())).shader
    shader.contrast_limits = (.15, .66)
    settings = grid.scale, shader.contrast_limits
    commits = []
    pack = dataset.pack_samples

    def track(holder, channels, offline):
        pack(holder, channels, offline)
        assert grid.key[:3] == mask.key[:3]
        assert settings == (grid.scale, shader.contrast_limits)
        commits.append(grid.key[1])

    monkeypatch.setattr(dataset, "pack_samples", track)
    projection = pan(25)
    handlers._poll()
    assert not grid.pending and not mask.pending
    if mode == "slice":
        monkeypatch.setattr(prefs, "ram_slice_cube", True)
    projection = pan(71)
    handlers._poll()
    first = grid.pending
    kind = "target" if mode in ("SINGLE", "slice") else "preview"
    assert f"Loading {kind}" in grid.loading_status()
    assert f"Loading {kind}" in mask.loading_status()
    assert first[0][1] == ("s0" if mode in ("SINGLE", "slice") else "s1")
    projection = pan(72)
    handlers._poll()
    assert grid.pending is first
    if mode == "sync":
        wait_until(lambda: stream.refresh(interactive=False))
    if mode == "switch":
        monkeypatch.setattr(prefs, "ram_loading", "SINGLE")
    wait_until(lambda: handlers._poll() and commits and commits[-1] == "s0")
    assert commits == (["s1", "s0"] if mode == "PROGRESSIVE" else ["s0"])
    assert grid.origin[0] == 48
    assert all(c.loading_status().startswith("Final · s0") for c in (grid, mask))


@pytest.mark.parametrize("mode, expected", [("PROGRESSIVE", "preview · s1"), ("SINGLE", "target · s0")])
def test_modal_ram_log(interactive_request, monkeypatch, mode, expected):
    from types import SimpleNamespace
    from microscopynodes.ui.operators import ImportOperator

    monkeypatch.setattr(addon_preferences(), "ram_loading", mode)
    job = pipeline.prepare_data(interactive_request, modal=True)
    try:
        ImportOperator._show_progress(SimpleNamespace(job=job), bpy.context)
        assert bpy.context.scene.MiN_progress_str.startswith(f"Loading {expected}")
        assert "Showing" not in bpy.context.scene.MiN_progress_str
        assert "Final" not in bpy.context.scene.MiN_progress_str
    finally:
        job.close()
        bpy.context.scene.MiN_progress_str = ""


@pytest.mark.parametrize("interactive_request", ["time"], indirect=True)
@pytest.mark.parametrize("mode", ["PROGRESSIVE", "SINGLE", "switch", "scrub", "sync", "initial", "render"])
def test_timepoint_resolution(interactive_request, mode, monkeypatch):
    from microscopynodes.streaming import dataset

    scene = bpy.context.scene
    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    if mode != "initial":
        wait_until(lambda: handlers._poll() and not grid.preview)
    start = "s1" if mode == "initial" else "s0"
    assert grid.key[:2] == mask.key[:2] == (0, start)
    prefs = addon_preferences()
    if mode == "SINGLE":
        monkeypatch.setattr(prefs, "ram_loading", "SINGLE")
    pack = dataset.pack_samples
    commits = []

    def track(holder, channels, offline):
        pack(holder, channels, offline)
        assert grid.key[:2] == mask.key[:2]
        assert grid.scale == (7 if mode == "initial" and grid.key[1] == "s1" else 240)
        assert holder.data.attributes["oid"].data[0].value == 10 + grid.key[0]
        commits.append(grid.key[:2])

    monkeypatch.setattr(dataset, "pack_samples", track)
    scene.frame_set(1)
    handlers._poll()
    kind = "target · t=1 · s0" if mode == "SINGLE" else "preview · t=1 · s1"
    for channel in stream.channels:
        assert f"t=0 · {start}" in channel.loading_status().splitlines()[0]
        assert f"Loading {kind}" in channel.loading_status()
    if mode == "scrub":
        wait_until(lambda: handlers._poll() and grid.staged_result is not None)
        scene.frame_set(2)
        handlers._poll()
        assert "Loading preview · t=2" in grid.loading_status()
    elif mode == "switch":
        monkeypatch.setattr(prefs, "ram_loading", "SINGLE")
    elif mode == "sync":
        wait_until(lambda: stream.refresh(interactive=False))
    elif mode == "render":
        scene.camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
        scene.collection.objects.link(scene.camera)
        scene.render.engine = "CYCLES"
        scene.cycles.samples = 1
        scene.render.resolution_x = scene.render.resolution_y = 16
        bpy.ops.render.render()
        assert commits == [(1, "s0")]
    frame = 2 if mode == "scrub" else 1
    wait_until(lambda: handlers._poll() and commits and commits[-1] == (frame, "s0"))
    levels = ["s1", "s0"] if mode in ("PROGRESSIVE", "scrub", "initial") else ["s0"]
    assert commits == [(frame, level) for level in levels]
    assert all(c.loading_status().startswith(f"Final · t={frame} · s0") for c in stream.channels)
