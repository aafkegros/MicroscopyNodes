"""Public file loading in a registered Blender session with an empty panel."""
from pathlib import Path

import bpy
import numpy as np
import pytest

import microscopynodes as min
from microscopynodes.blender_state import streams
from microscopynodes.handle_blender_structs.units import import_scale_for_extent
from microscopynodes.io.cache.generate import hash_path
from microscopynodes.ui.gui_to_data_model import parse_blender_ui
from microscopynodes.ui.preferences import addon_preferences
from .test_zarr_metadata import ZYX_AXES, level, write_multiscale


@pytest.fixture
def source(tmp_path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.MiN_import_loc = "XY_CENTER"
    bpy.context.scene.MiN_cache_option = "TEMPORARY"
    prefs = addon_preferences()
    old = prefs.ram_view
    prefs.ram_view = "NONE"
    try:
        yield write_multiscale(tmp_path / "cells.zarr", ZYX_AXES, [
            level("0", (8, 8, 8), [2.0, .123456789, .123456789], [1., 2., 3.]),
            level("1", (4, 4, 4), [4.0, .246913578, .246913578], [1., 2., 3.]),
        ])
    finally:
        streams.stop_streams()
        prefs.ram_view = old


@pytest.mark.parametrize("resolution", [None, 1])
def test_open_ram(source, resolution, monkeypatch):
    scene = min.Scene.current()
    assert not scene.scene.MiN_input_file
    if resolution is not None:
        scene.import_scale = "MICROMETER_SCALE"
    monkeypatch.setattr("microscopynodes.blender_state.in_memory.read_source_options",
                        lambda *args, **kw: pytest.fail("Rediscovered file levels"))
    ds = min.Dataset(source, resolution=resolution)
    assert isinstance(ds, min.Dataset)
    assert ds.scene.scene == scene.scene
    assert ds.axes.object and ds.slicecube.object
    assert next(iter(ds.volume.sources.values())).resolution == ("dynamic" if resolution is None else resolution)
    data = streams.stream_for_holder(ds.holder.object).channels[0].channel.data
    assert data.dataset_resolution == (resolution or 0)
    stream = streams.stream_for_holder(ds.holder.object)
    assert stream.channels[0].mode == ("Multiscale" if resolution is None else "Static Scale")
    assert len(stream.channels[0].levels) == 2
    assert ds.volume.exists and not ds.surface.exists and not ds.surface.channels
    with pytest.raises(RuntimeError, match="surface"):
        _ = ds.surface.node_tree
    extent = ds.holder.dataset_intermediate_bbox[2]
    if resolution is None:
        assert scene.import_scale == import_scale_for_extent(max(extent) * data.unit)
    else:
        assert scene.output_scale == 1e-6
        assert tuple(ds.holder.object.scale) == pytest.approx((1.,) * 3)
    assert tuple(ds.holder.object.location) == pytest.approx(-extent * [0.5, 0.5, 0] * data.unit / scene.output_scale)
    assert not scene.scene.MiN_input_file and scene.scene.MiN_reload is None


def test_reader_precision_and_gui_override(source):
    scene = bpy.context.scene
    scene.MiN_input_file = str(source)
    model = min.DatasetModel.from_file(source, cache_option="TEMPORARY")
    assert model.channels[0].data.dataset_resolution == 1
    gui = parse_blender_ui().channels[0]
    assert gui.data.affine == model.channels[0].data.affine
    assert gui.name == model.channels[0].name
    scene.MiN_x_size = 3.5
    expected = model.channels[0].data.affine_matrix.copy()
    expected[0, 0] = 3.5
    np.testing.assert_array_equal(parse_blender_ui().channels[0].data.affine_matrix, expected)
    assert min.SourceModel.from_file(source, name="DNA").name == "DNA"


@pytest.mark.parametrize("storage", ["TEMPORARY", "PATH", "WITH_PROJECT"])
def test_cache_locations(source, tmp_path, storage, monkeypatch):
    root = tmp_path / "cache"
    if storage == "TEMPORARY":
        monkeypatch.setattr("tempfile.gettempdir", lambda: str(root))
    elif storage == "WITH_PROJECT":
        original = bpy.path.abspath
        monkeypatch.setattr(bpy.path, "abspath", lambda path, **kw: str(root) if path == "//" else original(path, **kw))
    ds = min.Dataset(source, cache_option=storage, cache_path=root if storage == "PATH" else None)
    assert next(iter(ds.volume.sources.values())).resolution != "dynamic"
    inputs = next(iter(ds.volume.sources.values())).node.inputs
    assert Path(inputs["cache_dir"].default_value) == root
    assert inputs["dataset_hash"].default_value == hash_path(str(source))
    assert list((root / hash_path(str(source))).rglob("*.vdb"))


def test_invalid_options(source):
    for index in (-1, 2, True):
        with pytest.raises(ValueError, match="resolution"):
            min.Dataset(source, resolution=index)
    with pytest.raises(ValueError, match="IN_RAM"):
        min.Dataset(source, resolution="dynamic", cache_option="TEMPORARY")
    with pytest.raises(ValueError, match="cache"):
        min.Dataset(source, cache_option="PATH")
    assert not bpy.context.scene.objects


def test_reader_error_is_reported_to_script(source, tmp_path):
    path = write_multiscale(tmp_path / "invalid.zarr", [ZYX_AXES[0]] * 3, [
        level("0", (4, 4, 4), [1., 1., 1.]),
    ])
    bpy.context.scene.MiN_progress_str = "Panel progress"
    with pytest.raises(ValueError, match="invalid or unsupported OME-Zarr"):
        min.DatasetModel.from_file(path)
    assert bpy.context.scene.MiN_progress_str == "Panel progress"


def test_script_edits_are_validated_on_load(source):
    model = min.DatasetModel.from_file(source, resolution=0)
    channel = model.channels[0]
    channel.viz.name = "DNA"
    channel.viz.cmap = "viridis"
    channel.viz.surface = True
    channel.data.affine[0][3] = 15.0
    ds = min.Dataset(model)
    prepared = streams.stream_for_holder(ds.holder.object).channels[0].channel
    assert prepared.data.affine[0][3] == 15.0
    assert not hasattr(prepared, "viz")
    from cmap import Colormap
    ramp = ds.volume.channels["DNA"].shader.colormap
    np.testing.assert_allclose(ramp.lut(2), Colormap("viridis").lut(2), atol=1e-4)
    assert ds.surface.channels["DNA"].import_node.path == ds.volume.channels["DNA"].import_node.path
    assert channel.viz.cmap == "viridis"


def test_cache_change_on_reused_model(source, tmp_path):
    model = min.DatasetModel.from_file(source, cache_option="PATH", cache_path=tmp_path / "old")
    ds = min.Dataset(model)
    model.cache_path = str(tmp_path / "new")
    second = min.Dataset(model)
    for dataset, directory in [(ds, "old"), (second, "new")]:
        inputs = next(iter(dataset.volume.sources.values())).node.inputs
        assert Path(inputs["cache_dir"].default_value) == tmp_path / directory
        assert (tmp_path / directory / inputs["dataset_hash"].default_value).is_dir()


def test_axes_and_rescale_options(source, monkeypatch):
    monkeypatch.setattr(addon_preferences(), "rescale_trigger_gib", 0.0)
    model = min.DatasetModel.from_file(source, axes_order="xyz", cache_option="TEMPORARY")
    assert model.channels[0].data.axes_order == "xyz"
    assert model.channels[0].data.dataset_resolution == 5
    scene = bpy.context.scene
    scene.MiN_input_file = str(source)
    scene.MiN_axes_order = "xyz"
    gui = parse_blender_ui()
    assert gui.channels[0].data.affine == model.channels[0].data.affine
    assert gui.channels[0].data.source_axes_order == "xyz"
