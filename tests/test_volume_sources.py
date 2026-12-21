import struct

import bpy
import h5py
import numpy as np
import pytest

from microscopynodes.file_to_array import selected_dataset_model
from microscopynodes.file_to_array.sources import get_loader, open_source_array
from microscopynodes.io.multiscale import Level


def write_mrc(path, endian="<", mapping=(1, 2, 3), space_group=1):
    values = np.arange(60, dtype=endian + "u2").reshape(4, 3, 5)
    header = bytearray(1024)
    struct.pack_into(endian + "10i", header, 0, 5, 3, 4, 6, 0, 0, 0, 5, 3, 2)
    struct.pack_into(endian + "3f", header, 40, 10, 9, 8)
    struct.pack_into(endian + "3i", header, 64, *mapping)
    struct.pack_into(endian + "2i", header, 88, space_group, 32)
    struct.pack_into(endian + "3f", header, 196, -2, 5, 1)
    header[208:214] = b"MAP " + (b"DA" if endian == "<" else b"\x11\x11")
    path.write_bytes(header + bytes(32) + values.tobytes())
    return values


def write_pyramid(path):
    pixels = np.arange(2 * 2 * 4 * 6 * 8, dtype="u2").reshape(2, 2, 4, 6, 8) + 40000
    ims = path.suffix == ".ims"
    with h5py.File(path, "w") as file:
        if ims:
            image = file.create_group("DataSetInfo/Image")
            image.attrs["Unit"] = np.frombuffer(b"nm", "S1")
            for i, extent in enumerate((16, 18, 16)):
                image.attrs[f"ExtMin{i}"] = str(i)
                image.attrs[f"ExtMax{i}"] = str(i + extent)
        for c, setup in enumerate((2, 10)):
            if ims:
                channel = file.create_group(f"DataSetInfo/Channel {setup}")
                channel.attrs["Name"] = np.frombuffer(f"Ch {c}".encode(), "S1")
            else:
                file[f"s{setup:02}/resolutions"] = [[1, 1, 1], [2, 2, 1]]
            for t in range(2):
                for level in range(2):
                    data = pixels[t, c, :, ::level+1, ::level+1]
                    if ims:
                        group = file.create_group(
                            f"DataSet/ResolutionLevel {level}/TimePoint {t}/Channel {setup}")
                        for axis, n in zip("ZYX", data.shape):
                            group.attrs[f"ImageSize{axis}"] = np.frombuffer(str(n).encode(), "S1")
                        group.create_dataset("Data", data=np.pad(data, (0, 1)), chunks=(2, 2, 2))
                    else:
                        file.create_dataset(f"t{t:05}/s{setup:02}/{level}/cells",
                                            data=data.view("i2"), compression="gzip")
    if not ims:
        views = "".join(
            f"<ViewSetup><id>{setup}</id><name>Ch {c}</name>"
            "<voxelSize><unit>nm</unit><size>2 3 4</size></voxelSize></ViewSetup>"
            for c, setup in enumerate((2, 10))
        )
        path.with_suffix(".xml").write_text(
            f"<SpimData><SequenceDescription><ImageLoader><hdf5>{path.name}</hdf5></ImageLoader>"
            f"<ViewSetups>{views}</ViewSetups></SequenceDescription></SpimData>")
    return pixels


@pytest.mark.parametrize("suffix", [".h5", ".xml", ".ims"])
def test_hdf5_levels_and_reopen(tmp_path, suffix):
    path = tmp_path / ("image" + suffix)
    pixels = write_pyramid(path.with_suffix(".h5") if suffix == ".xml" else path)
    fine, coarse = get_loader(path).native_options(path)
    assert [ch.source_name for ch in fine.sources] == ["Ch 0", "Ch 1"]
    for index, model in enumerate((fine, coarse)):
        data = model.sources[1]
        assert data.unit == 1e-9
        assert data.frame_end == 1
        assert data.dataset_resolution == index
        np.testing.assert_allclose(data.affine_matrix.diagonal(), [2*(index+1), 3*(index+1), 4, 1])
        if suffix == ".ims":
            np.testing.assert_allclose(data.affine_matrix[:3, 3], [1 + index, 2.5 + 1.5 * index, 4])
            from microscopynodes.data_model import DatasetModel
            bounds = DatasetModel(channels=model.sources).intermediate_bbox
            np.testing.assert_allclose(bounds[0], [0, 1, 2])
            np.testing.assert_allclose(bounds[1], [16, 19, 18])
        expected = pixels[:, 1, :, ::index+1, ::index+1]
        np.testing.assert_array_equal(data.data.compute(), expected)
        restored = type(data).model_validate_json(data.model_dump_json())
        level = Level.from_channel(restored, fine.sources[1])
        np.testing.assert_array_equal(level.frame(1).compute(), expected[1].T)


@pytest.mark.parametrize("endian", ["<", ">"])
def test_mrc_metadata_and_reopen(tmp_path, endian):
    path = tmp_path / "image.MRC"
    pixels = write_mrc(path, endian, (2, 1, 3))
    [model] = get_loader(path).native_options(path)
    data = model.sources[0]
    assert data.unit == 1e-10
    assert data.axes_order == "zxy"
    np.testing.assert_allclose(data.affine_matrix.diagonal(), [2, 3, 4, 1])
    np.testing.assert_allclose(data.affine_matrix[:3, 3], [-2, 5, 1])
    np.testing.assert_array_equal(open_source_array(path).compute(), pixels)
    np.testing.assert_array_equal(Level.from_channel(data, data).frame(0).compute(), pixels.transpose(1, 2, 0))


def test_mrc_stack_and_truncation(tmp_path):
    path = tmp_path / "stack.mrc"
    pixels = write_mrc(path, space_group=401)
    array = open_source_array(path)
    np.testing.assert_array_equal(array[1].compute(), pixels[2:])
    # Windows prevents truncating the file backing a live memory map.
    truncated = tmp_path / "truncated.mrc"
    truncated.write_bytes(path.read_bytes()[:-2])
    with pytest.raises(ValueError, match="Truncated"):
        open_source_array(truncated)


@pytest.mark.parametrize("suffix", [".mrc", ".hdf5", ".ims"])
def test_blender_source_selection(tmp_path, suffix):
    from .utils import do_load, prep_load

    prep_load()
    path = tmp_path / ("image" + suffix)
    mrc = suffix == ".mrc"
    pixels = write_mrc(path) if mrc else write_pyramid(path)
    scene = bpy.context.scene
    try:
        scene.MiN_cache_option = "PATH"
        scene.MiN_cache_path = str(tmp_path)
        scene.MiN_input_file = str(path)
        assert scene.MiN_enable_ui
        assert len(scene.MiN_array_options) == (1 if mrc else 2)
        assert len(scene.MiN_channelList) == (1 if mrc else 2)
        scene.MiN_selected_array_option = "0"
        data = selected_dataset_model().channels[0].data
        np.testing.assert_array_equal(data.data.compute(), pixels if mrc else pixels[:, 0])
        model = do_load()
        assert scene.MiN_reload is not None
        assert model.channels[0].data.source == str(path)
    finally:
        scene.MiN_input_file = ""


def test_bdv_without_xml_reads_only_requested_chunk(tmp_path, monkeypatch):
    path = tmp_path / "signed.h5"
    with h5py.File(path, "w") as file:
        file.create_group("s00").attrs["dataType"] = "int16"
        file.create_dataset("t00000/s00/0/cells", data=-np.ones((4, 6, 8), "i2"),
                            chunks=(2, 3, 4))
    reads = []
    read = h5py.Dataset.__getitem__

    def record_read(dataset, key):
        if dataset.name.endswith("/cells"):
            reads.append(key)
        return read(dataset, key)

    monkeypatch.setattr(h5py.Dataset, "__getitem__", record_read)
    array = open_source_array(path)
    assert reads == []
    assert array[0, 0, 0, 0, 0].compute() == -1
    assert len(reads) == 1


def test_reject_unrelated_hdf5(tmp_path):
    path = tmp_path / "unrelated.h5"
    with h5py.File(path, "w") as file:
        file["values"] = [1, 2, 3]
    with pytest.raises(ValueError, match="BigDataViewer"):
        open_source_array(path)


@pytest.mark.parametrize("suffix", [".h5", ".ims"])
def test_ram_worker_reads_hdf5_pyramid(tmp_path, suffix):
    from types import SimpleNamespace
    from microscopynodes.io.multiscale import plan_view
    from microscopynodes.io.reader_process import ReaderPool

    path = tmp_path / ("preview" + suffix)
    pixels = write_pyramid(path)
    fine, coarse = get_loader(path).native_options(path)
    level = Level.from_channel(coarse.sources[1], fine.sources[1])
    plan = plan_view([level], None, 1 << 20)
    pool = ReaderPool()
    try:
        [result] = pool.read_sync(SimpleNamespace(registration=1), [(plan, 1, 0)])
        np.testing.assert_array_equal(result, pixels[1, 1, :, ::2, ::2].T)
    finally:
        pool.close()


@pytest.mark.parametrize("shuffle", [False, True])
@pytest.mark.parametrize("grouped", [False, True])
def test_ims_lz4_partial_chunks_without_hdf5_plugin(tmp_path, monkeypatch, shuffle, grouped):
    from microscopynodes.file_to_array.sources import chunks

    if grouped:
        monkeypatch.setattr(chunks, "TARGET_BLOCKS", 1)
    import imagecodecs

    path = tmp_path / "lz4.ims"
    pixels = (np.arange(6 * 8 * 8, dtype="u2") * 317).reshape(6, 8, 8)
    with h5py.File(path, "w") as file:
        group = file.create_group("DataSet/ResolutionLevel 0/TimePoint 0/Channel 0")
        group.attrs["ImageSizeX"] = "7"
        group.attrs["ImageSizeZ"] = "5"
        dataset = group.create_dataset(
            "Data", shape=pixels.shape, chunks=(2, 8, 8), dtype=pixels.dtype,
            compression=32004, allow_unknown_filter=True, shuffle=shuffle, fillvalue=42,
        )
        raw = pixels[:2].tobytes()
        if shuffle:
            raw = pixels[:2].view("u1").reshape(-1, 2).T.tobytes()
        dataset.id.write_direct_chunk((0, 0, 0), imagecodecs.lz4h5_encode(raw))
        # The middle chunk is unallocated, the last chunk skipped all filters.
        dataset.id.write_direct_chunk((4, 0, 0), pixels[4:].tobytes(),
                                      filter_mask=3 if shuffle else 1)
    pixels[2:4] = 42
    monkeypatch.setattr(h5py.h5z, "filter_avail", lambda filter_id: False)
    array = open_source_array(path)[0, 0]
    assert array.numblocks == ((1, 1, 1) if grouped else (3, 1, 1))
    np.testing.assert_array_equal(array.compute(), pixels[:5, :, :7])
    np.testing.assert_array_equal(array[1::2, :, ::2].compute(), pixels[1:5:2, :, :7:2])


def test_load_error_can_be_copied_after_report():
    from types import SimpleNamespace
    from microscopynodes.ui.ops import CopyLoadMessageOperator, report_load_error

    reports = []
    operator = SimpleNamespace(report=lambda flags, message: reports.append(message))
    context = SimpleNamespace(scene=SimpleNamespace(), window_manager=SimpleNamespace())
    message = "Could not read dataset\n" + "long path " * 50
    report_load_error(operator, context, RuntimeError(message))
    assert reports == [message]
    CopyLoadMessageOperator.execute(None, context)
    assert context.window_manager.clipboard == "Load failed: " + message


@pytest.mark.parametrize("storage", ["IN_RAM", "PATH"])
def test_translated_ims_fits_axes_and_slice_cube(tmp_path, storage):
    from mathutils import Vector
    from microscopynodes.blender_state import Dataset
    from microscopynodes.blender_state.streams import stop_streams
    from microscopynodes.ui.preferences import addon_preferences
    from .utils import do_load, prep_load

    path = tmp_path / "cropped.ims"
    origin = np.array([1000000., -600000., 250000.])
    extent = np.array([4., 8., 2.])
    with h5py.File(path, "w") as file:
        image = file.create_group("DataSetInfo/Image")
        for i in range(3):
            image.attrs[f"ExtMin{i}"] = str(origin[i])
            image.attrs[f"ExtMax{i}"] = str(origin[i] + extent[i])
        file["DataSet/ResolutionLevel 0/TimePoint 0/Channel 0/Data"] = (
            np.arange(1, 1025, dtype="u2").reshape(8, 8, 16))

    prep_load()
    scene = bpy.context.scene
    prefs = addon_preferences()
    old = prefs.ram_view, prefs.ram_slice_cube
    try:
        prefs.ram_view, prefs.ram_slice_cube = "NONE", True
        scene.MiN_cache_option = storage
        scene.MiN_cache_path = str(tmp_path)
        scene.property_unset("MiN_import_loc")
        assert scene.MiN_import_loc == "ZERO"
        scene.MiN_input_file = str(path)
        scene.MiN_channelList[0].volume = True
        do_load()
        dataset = Dataset.from_holder(scene.MiN_reload)
        np.testing.assert_allclose(dataset.holder.dataset_intermediate_bbox[0], origin)
        scale = np.asarray(dataset.holder.object.scale)
        np.testing.assert_allclose(dataset.holder.object.location, origin * scale)
        size = extent * scale
        for placement, lower in [
            ("XY_CENTER", -size * [.5, .5, 0]),
            ("XYZ_CENTER", -size / 2),
            ("ZERO", origin * scale),
        ]:
            scene.MiN_import_loc = placement
            bpy.context.view_layer.update()
            deps = bpy.context.evaluated_depsgraph_get()
            for part in (dataset.volume, dataset.axes, dataset.slicecube):
                obj = part.object.evaluated_get(deps)
                corners = np.array([obj.matrix_world @ Vector(v) for v in obj.bound_box])
                # Axes include the width of the lines around the image.
                tolerance = size.max() * .005 if part.object == dataset.axes.object else 2e-5
                np.testing.assert_allclose(corners.min(0), lower, atol=tolerance)
                np.testing.assert_allclose(corners.max(0), lower + size, atol=tolerance)
    finally:
        stop_streams()
        prefs.ram_view, prefs.ram_slice_cube = old
        scene.MiN_reload = None


@pytest.mark.parametrize("suffix", [".mrc", ".rec", ".h5", ".xml", ".IMS", ".nd2"])
def test_experimental_metadata_error(tmp_path, suffix):
    scene = bpy.context.scene
    scene.MiN_input_file = str(tmp_path / ("missing" + suffix))
    assert not scene.MiN_enable_ui
    assert scene.MiN_progress_str.startswith("Error loading file:")
    assert "experimental" in scene.MiN_progress_str
    assert "example file" in scene.MiN_progress_str
    assert "https://github.com/aafkegros/MicroscopyNodes/issues/new" in scene.MiN_progress_str


@pytest.mark.parametrize("path", ["sample.tif", "sample.ome.tiff", "sample.ome.zarr/0", "unknown.xyz"])
def test_stable_and_unknown_formats_keep_original_error(path):
    from microscopynodes.file_to_array.gui_adapter import load_error_message

    assert load_error_message(path, ValueError("Invalid metadata")) == "Invalid metadata"


def test_experimental_error_uses_active_import_and_copies_notice():
    from types import SimpleNamespace
    from microscopynodes.ui.ops import CopyLoadMessageOperator, report_load_error

    reports = []
    channel = SimpleNamespace(data=SimpleNamespace(source="sample.ims"))
    operator = SimpleNamespace(dataset_model=SimpleNamespace(channels=[channel]),
                               report=lambda flags, message: reports.append(message))
    context = SimpleNamespace(scene=SimpleNamespace(MiN_input_file="changed.tif"),
                              window_manager=SimpleNamespace())
    report_load_error(operator, context, RuntimeError("Cannot read data"))
    CopyLoadMessageOperator.execute(None, context)
    assert reports[0].startswith("Cannot read data")
    assert "experimental" in reports[0]
    assert context.window_manager.clipboard == "Load failed: " + reports[0]
