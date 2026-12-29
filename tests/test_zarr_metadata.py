import bpy
import numpy as np
import pytest
import zarr
from mathutils import Vector

from microscopynodes import Dataset
from microscopynodes.ui.settings import parse_channellist
from microscopynodes.ui.preferences import addon_preferences

from .utils import do_load, prep_load


@pytest.fixture(autouse=True)
def default_channel_preferences():
    prefs = addon_preferences(bpy.context)
    if len(prefs.channels) == 0:
        prefs.set_channels(bpy.context)


def axis(name, kind="space", unit=None):
    metadata = {"name": name, "type": kind}
    if unit is not None:
        metadata["unit"] = unit
    return metadata


ZYX_AXES = [axis(name, unit="micrometer") for name in "zyx"]
CZYX_AXES = [axis("c", "channel"), *ZYX_AXES]


def level(path, shape, scale, translation=None):
    transformations = [{"type": "scale", "scale": scale}]
    if translation is not None:
        transformations.append({"type": "translation", "translation": translation})
    return path, shape, transformations


def level_0_6(path, transformations, output):
    transform = transformations[0]
    if len(transformations) > 1:
        transform = {"type": "sequence", "transformations": transformations}
    return {
        "path": path,
        "coordinateTransformations": [
            {**transform, "input": {"path": path}, "output": {"name": output}},
        ],
    }


def write_multiscale(
    path, axes, levels, *, version="0.4", omero=None, additional_systems=(), additional_transformations=()
):
    if version == "0.6":
        output = "physical"
        multiscale = {
            "coordinateSystems": [{"name": output, "axes": axes}, *additional_systems],
            "datasets": [level_0_6(key, transforms, output) for key, _, transforms in levels],
        }
        if additional_transformations:
            multiscale["coordinateTransformations"] = additional_transformations
    else:
        multiscale = {
            "axes": axes,
            "datasets": [{"path": key, "coordinateTransformations": transforms} for key, _, transforms in levels],
        }

    metadata = {"multiscales": [multiscale]}
    if omero is not None:
        metadata["omero"] = omero
    if version == "0.4":
        multiscale["version"] = version
        attrs = metadata
    else:
        attrs = {"ome": {"version": version, **metadata}}

    group = zarr.open_group(path, mode="w", zarr_format=2 if version == "0.4" else 3)
    for key, shape, _ in levels:
        group.create_array(key, shape=shape, dtype="uint16", chunks=shape)
    group.attrs.update(attrs)
    return path


def load(path):
    scene = bpy.context.scene
    scene.MiN_input_file = str(path)
    return scene


def imported_affine():
    return parse_channellist()[0].data.affine_matrix


@pytest.mark.parametrize("version", ["0.4", "0.5"])
def test_zarr_scales_unit_and_channel_names(tmp_path, version):
    window = {"min": 0, "max": 65535, "start": 0, "end": 65535}
    omero = {
        "channels": [
            {"label": "DAPI", "color": "0000FF", "window": window},
            {"label": "GFP", "color": "00FF00", "window": window},
        ],
    }
    levels = [
        level("0", (2, 8, 64, 64), [1, 2.0, 0.5, 0.5]),
        level("1", (2, 8, 32, 32), [1, 2.0, 1.0, 1.0]),
    ]
    scene = load(write_multiscale(tmp_path / "image.zarr", CZYX_AXES, levels, version=version, omero=omero))

    assert scene.MiN_enable_ui
    assert scene.MiN_axes_order == "czyx"
    assert scene.MiN_unit == "MICROMETER"
    assert [channel.name for channel in scene.MiN_channelList] == ["DAPI", "GFP"]
    assert [(option.x_size, option.z_size) for option in scene.MiN_array_options] == [(0.5, 2.0), (1.0, 2.0)]
    scene.MiN_cache_option = "IN_RAM"
    scene.MiN_selected_array_option = "DYNAMIC"
    assert (scene.MiN_x_size, scene.MiN_y_size, scene.MiN_z_size) == (0.5, 0.5, 2.0)
    assert parse_channellist()[0].data.data_shape == (8, 64, 64)
    assert imported_affine().diagonal()[:3] == pytest.approx([0.5, 0.5, 2.0])
    scene.MiN_ui_xy_size = 0.75
    assert imported_affine().diagonal()[:3] == pytest.approx([0.75, 0.75, 2.0])
    scene.MiN_selected_array_option = "1"
    assert (scene.MiN_x_size, scene.MiN_z_size) == (1.0, 2.0)
    assert scene.MiN_y_size == 1.0
    scene.MiN_x_size = 0.75
    assert imported_affine().diagonal()[:3] == pytest.approx([0.75, 1.0, 2.0])
    scene.MiN_ui_xy_size = 0.75
    assert imported_affine().diagonal()[:3] == pytest.approx([0.75, 0.75, 2.0])


def test_zarr_0_6_multiscale_loads(tmp_path):
    path = write_multiscale(
        tmp_path / "v06.zarr",
        ZYX_AXES,
        [level("s0", (8, 64, 64), [2.0, 0.5, 0.5])],
        version="0.6",
        additional_systems=[{"name": "stage", "axes": ZYX_AXES}],
        additional_transformations=[
            {
                "type": "translation",
                "input": {"name": "physical"},
                "output": {"name": "stage"},
                "translation": [100.0, 250.0, 250.0],
            },
        ],
    )
    scene = load(path)

    assert scene.MiN_enable_ui
    assert scene.MiN_axes_order == "zyx"
    assert (scene.MiN_x_size, scene.MiN_z_size) == (0.5, 2.0)


@pytest.mark.parametrize("version", ["0.4", "0.6"])
def test_zarr_anisotropic_xy_pixel_sizes(tmp_path, version):
    levels = [
        level("0", (2, 8, 64, 64), [1, 2.0, 0.5, 0.25]),
        level("1", (2, 8, 32, 32), [1, 2.0, 1.0, 0.5]),
    ]
    scene = load(write_multiscale(tmp_path / "aniso.zarr", CZYX_AXES, levels, version=version))

    assert [(option.x_size, option.y_size) for option in scene.MiN_array_options] == [(0.25, 0.5), (0.5, 1.0)]
    scene.MiN_selected_array_option = "1"
    assert scene.MiN_y_size == pytest.approx(1.0)
    assert imported_affine().diagonal()[:3] == pytest.approx([0.5, 1.0, 2.0]), "x, y and z of the selected level"

    scene.MiN_x_size = 0.1
    assert imported_affine().diagonal()[:3] == pytest.approx([0.1, 1.0, 2.0])
    scene.MiN_y_size = 0.8
    assert imported_affine().diagonal()[:3] == pytest.approx([0.1, 0.8, 2.0])

    scene.MiN_selected_array_option = "0"
    assert imported_affine().diagonal()[:3] == pytest.approx([0.25, 0.5, 2.0])


def test_zarr_anisotropic_dataset_has_physical_extents(tmp_path):
    prep_load()
    levels = [level("0", (8, 16, 16), [1.0, 2.0, 0.5])]
    load(write_multiscale(tmp_path / "aniso.zarr", ZYX_AXES, levels))
    do_load()

    holder = Dataset.from_holder(bpy.context.scene.MiN_reload).holder
    assert holder.dataset_extents == pytest.approx([16 * 0.5, 16 * 2.0, 8 * 1.0])


@pytest.mark.parametrize("version", ["0.4", "0.6"])
def test_zarr_space_axes_in_different_units_are_converted(tmp_path, version):
    axes = [axis("z", unit="micrometer"), axis("y", unit="nanometer"), axis("x", unit="nanometer")]
    levels = [level("0", (4, 8, 8), [2.0, 500.0, 250.0])]
    scene = load(write_multiscale(tmp_path / "mixed_units.zarr", axes, levels, version=version))

    assert scene.MiN_unit == "MICROMETER", "the unit of the first space axis"
    assert (scene.MiN_x_size, scene.MiN_y_size, scene.MiN_z_size) == pytest.approx((0.25, 0.5, 2.0))


def test_zarr_space_axes_with_unspecified_unit_are_not_converted(tmp_path):
    axes = [axis("z", unit="micrometer"), axis("y"), axis("x", unit="micrometer")]
    levels = [level("0", (4, 8, 8), [2.0, 0.5, 0.25])]
    scene = load(write_multiscale(tmp_path / "unspecified_unit.zarr", axes, levels))

    assert scene.MiN_enable_ui
    assert scene.MiN_unit == "MICROMETER"
    assert (scene.MiN_x_size, scene.MiN_y_size, scene.MiN_z_size) == pytest.approx((0.25, 0.5, 2.0))


@pytest.mark.parametrize("version", ["0.4", "0.6"])
def test_zarr_each_level_keeps_its_own_translation(tmp_path, version):
    levels = [
        level("0", (4, 16, 16), [1.0, 0.5, 0.5], translation=[10.0, 20.0, 30.0]),
        level("1", (4, 8, 8), [1.0, 1.0, 1.0], translation=[10.0, 20.25, 30.25]),
    ]
    scene = load(write_multiscale(tmp_path / "translated.zarr", ZYX_AXES, levels, version=version))

    scene.MiN_selected_array_option = "1"
    scene.MiN_x_size = 0.75
    affine = imported_affine()
    assert affine.diagonal()[:3] == pytest.approx([0.75, 1.0, 1.0])
    assert affine[:3, 3] == pytest.approx([30.25, 20.25, 10.0])

    scene.MiN_selected_array_option = "0"
    assert imported_affine()[:3, 3] == pytest.approx([30.0, 20.0, 10.0])


@pytest.mark.parametrize("shift", [0.0, 0.25])
def test_dynamic_origin_uses_pixel_centers(tmp_path, shift):
    from microscopynodes.streaming.dataset import ChannelStream
    from microscopynodes.ui.file_selection import dataset_options

    levels = [
        level("0", (4, 17, 17), [1, .5, .5], translation=[10, 20, 30]),
        level("1", (4, 9, 9), [1, 1, 1], translation=[10, 20 + shift, 30 + shift]),
    ]
    scene = load(write_multiscale(tmp_path / "centers.zarr", ZYX_AXES, levels))
    scene.MiN_cache_option = "IN_RAM"
    scene.MiN_selected_array_option = "DYNAMIC"
    channel = parse_channellist()[0]
    options = [model.channels[0].data for model in dataset_options()]
    fine, coarse = ChannelStream(channel, options, dynamic=True).levels
    assert fine.step == (1, 1, 1)
    assert coarse.step == (2, 2, 1)
    assert coarse.offset == pytest.approx((2 * shift, 2 * shift, 0))
    origin = channel.data.affine_matrix @ [*coarse.offset, 1]
    assert origin[:3] == pytest.approx([30 + shift, 20 + shift, 10])


def surface_center_and_size(path, level):
    prep_load()
    scene = load(path)
    scene.MiN_selected_array_option = str(scene.MiN_array_options[level].identifier)
    for channel in scene.MiN_channelList:
        channel.surface = True
    do_load()
    surface = Dataset.from_holder(bpy.context.scene.MiN_reload).surface.object
    depsgraph = bpy.context.evaluated_depsgraph_get()
    corners = np.array([surface.matrix_world @ Vector(corner) for corner in surface.evaluated_get(depsgraph).bound_box])
    return (corners.min(axis=0) + corners.max(axis=0)) / 2, corners.max(axis=0) - corners.min(axis=0)


def test_zarr_levels_line_up_with_translation(tmp_path):
    # Pixel centers are at index * scale + translation, so a block of 8 pixels at level 0 covers the same space as the
    # block of 4 pixels of the 2x coarser level 1, whose first pixel center lies half a level 0 pixel further.
    # Only the centers are compared: where the surface is drawn around the block depends on the pixel size.
    levels = [
        level("0", (16, 16, 16), [1.0, 1.0, 1.0], translation=[0.0, 0.0, 0.0]),
        level("1", (8, 8, 8), [2.0, 2.0, 2.0], translation=[0.5, 0.5, 0.5]),
    ]
    path = write_multiscale(tmp_path / "pyramid.zarr", ZYX_AXES, levels)
    group = zarr.open_group(path, mode="a")
    group["0"][4:12, 4:12, 4:12] = 60000
    group["1"][2:6, 2:6, 2:6] = 60000

    center0, size0 = surface_center_and_size(path, level=0)
    center1, size1 = surface_center_and_size(path, level=1)

    assert np.all(size0 > 0.1) and np.all(size1 > 0.1), "the surfaces exist"
    assert center1 == pytest.approx(center0, abs=2e-3)


def test_zarr_with_duplicate_axes_is_rejected(tmp_path):
    axes = [axis("z"), axis("y"), axis("y")]
    levels = [level("0", (3, 8, 8), [1.0] * 3)]
    scene = load(write_multiscale(tmp_path / "duplicate_axes.zarr", axes, levels))

    assert not scene.MiN_enable_ui
    assert len(scene.MiN_array_options) == 0
    assert scene.MiN_progress_str.startswith("Found invalid or unsupported OME-Zarr")


def test_windows_zarr_child_path():
    from microscopynodes.io.readers import ZarrLoader, get_loader

    assert isinstance(get_loader(r"C:\images\scene.zarr\tiles\t1"), ZarrLoader)


def test_zarr_scene_group_points_to_its_images(tmp_path):
    import clearscale as cs

    def tile():
        return cs.Multiscale.from_single(cs.Scale(shape=cs.Shape(y=16, x=16), pixel_size=cs.PixelSize(y=0.5, x=0.5)))

    tile1, tile2 = tile(), tile()
    scene_metadata = cs.Scene.from_shared_coordinate_system(
        coordinate_system="stage",
        connections=[
            cs.Scene.Connection(tile1, to_shared=cs.Translation(y=0.0, x=0.0), path="tiles/t1"),
            cs.Scene.Connection(tile2, to_shared=cs.Translation(y=0.0, x=8.0), path="tiles/t2"),
        ],
    )
    root = zarr.open_group(tmp_path / "scene.zarr", mode="w", zarr_format=3)
    root.attrs.update(cs.OmeZarrGroup.from_single(scene_metadata).to_attrs(version="0.6"))
    for child_path, child in scene_metadata.multiscale_paths.items():
        child_group = root.require_group(child_path)
        child_group.attrs.update(cs.OmeZarrGroup.from_single(child).to_attrs(version="0.6"))
        for key in child:
            child_group.create_array(key, shape=(16, 16), dtype="uint16", chunks=(16, 16))

    scene = load(tmp_path / "scene.zarr")
    assert not scene.MiN_enable_ui
    assert "tiles/t1" in scene.MiN_progress_str

    scene = load(tmp_path / "scene.zarr" / "tiles" / "t1")
    assert scene.MiN_enable_ui
    assert scene.MiN_axes_order == "yx"
    assert scene.MiN_x_size == 0.5


@pytest.mark.parametrize("version", ["0.4", "0.5"])
def test_remote_metadata_refetched_on_path_change(tmp_path, monkeypatch, version):
    from microscopynodes.io.readers import ZarrLoader
    from microscopynodes.ui import file_selection as gui

    uri = f"https://example.invalid/{version}.zarr"
    axes = [axis("t", "time", "second"), *CZYX_AXES]
    levels = [level("0", (3, 2, 4, 8, 8), [1, 1, 1, 1, 1]),
              level("1", (3, 2, 4, 4, 4), [1, 1, 1, 2, 2])]
    path = write_multiscale(tmp_path / "image.zarr", axes, levels, version=version)
    opens = []

    def open_group(self, source):
        opens.append(source)
        return zarr.open_group(path, mode="r")

    def unexpected(*args, **kwargs):
        pytest.fail("Reopened a level instead of using the prefetched arrays")

    monkeypatch.setattr(gui, "_ACTIVE_OPTIONS", {})
    monkeypatch.setattr(ZarrLoader, "open_zarr", open_group)
    monkeypatch.setattr(ZarrLoader, "open_array", unexpected)
    monkeypatch.setattr(zarr, "open_array", unexpected)
    scene = load(uri)
    assert scene.MiN_enable_ui and len(scene.MiN_array_options) == 2
    assert gui.channel_data_model(0).frame_end == 2
    scene.MiN_selected_array_option = "0"
    assert gui.dataset_options(uri, scene.MiN_axes_order)[0] is gui.selected_dataset_model()
    assert opens == [uri]
    scene.MiN_input_file = ""
    zarr.open_group(path, mode="r+")["0"].resize((3, 2, 4, 16, 16))
    scene.MiN_input_file = uri
    assert opens == [uri, uri]
    assert scene.MiN_array_options[0].shape() == [3, 2, 4, 16, 16]
    scene.MiN_input_file = ""


def test_offline_access_before_opening_store(tmp_path, monkeypatch):
    from microscopynodes.io.readers import zarr as reader

    assert reader.online_access() == bpy.app.online_access
    monkeypatch.setattr(reader, "online_access", lambda: False)
    loader = reader.ZarrLoader()
    path = tmp_path / "local.zarr"
    zarr.open_group(path, mode="w")
    assert loader.open_zarr(path).read_only

    def unexpected(*args, **kwargs):
        pytest.fail("Attempted to open a remote store while offline")

    monkeypatch.setattr(zarr, "open_group", unexpected)
    monkeypatch.setattr(reader, "_s3_store", unexpected)
    for scheme in ("http", "https", "s3"):
        with pytest.raises(RuntimeError, match="Allow Online Access"):
            loader.open_array(f"{scheme}://example.invalid/data.zarr")


def test_offline_after_remote_metadata(tmp_path, monkeypatch):
    from microscopynodes import DatasetModel
    from microscopynodes.importing import pipeline
    from microscopynodes.io.readers import zarr as reader
    from microscopynodes.streaming.multiscale import Level, plan_view
    from microscopynodes.streaming.reader_process import ReaderProcess

    uri = "https://example.invalid/image.zarr"
    path = write_multiscale(tmp_path / "image.zarr", CZYX_AXES,
                            [level("0", (1, 4, 4, 4), [1, 1, 1, 1])], version="0.5")
    group = zarr.open_group(path, mode="r")
    monkeypatch.setattr(zarr, "open_group", lambda *args, **kwargs: group)
    monkeypatch.setattr(reader, "online_access", lambda: True)
    model = DatasetModel.from_file(uri, cache_option="PATH", cache_path=str(tmp_path))
    request = pipeline.build_request(model)
    data = model.channels[0].data
    plan = plan_view([Level.from_channel(data, data)], None, 1 << 20)

    monkeypatch.setattr(reader, "online_access", lambda: False)
    with pytest.raises(RuntimeError, match="Allow Online Access"):
        pipeline.prepare_data(request, modal=True)
    worker = ReaderProcess()
    with pytest.raises(RuntimeError, match="Allow Online Access"):
        worker.start(object(), [(plan, 0, 0)])
    assert worker.process is None


def test_online_access_panel_and_retry(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from microscopynodes.io.readers import zarr as reader
    from microscopynodes.ui import panel

    app = SimpleNamespace(online_access=False, online_access_override=False)
    monkeypatch.setattr(panel, "bpy", SimpleNamespace(app=app))
    monkeypatch.setattr(reader, "online_access", lambda: app.online_access)
    uri = "https://example.invalid/retry.zarr"
    path = write_multiscale(tmp_path / "image.zarr", CZYX_AXES,
                            [level("0", (1, 4, 4, 4), [1, 1, 1, 1])], version="0.5")
    group = zarr.open_group(path, mode="r")
    monkeypatch.setattr(zarr, "open_group", lambda *args, **kwargs: group)
    scene = load(uri)
    assert not scene.MiN_enable_ui
    layout = Mock()
    panel.draw_online_access(layout, bpy.context)
    layout.prop.assert_called_once_with(bpy.context.preferences.system, "use_online_access",
                                        text="Allow Online Access", toggle=True)

    app.online_access_override = True
    layout.reset_mock()
    panel.draw_online_access(layout, bpy.context)
    layout.prop.assert_not_called()
    assert "--offline-mode" in layout.label.call_args.kwargs["text"]

    app.online_access_override = False
    app.online_access = True
    panel.draw_online_access(layout, bpy.context)
    row = layout.row.return_value
    assert row.operator_context == "EXEC_DEFAULT"
    assert row.operator.call_args.args[0] == "microscopynodes.select_path"
    assert row.operator.return_value.filepath == uri
    assert bpy.ops.microscopynodes.select_path(filepath=uri) == {"FINISHED"}
    assert scene.MiN_enable_ui and reader.OFFLINE_ERROR not in scene.MiN_progress_str
    scene.MiN_input_file = ""
