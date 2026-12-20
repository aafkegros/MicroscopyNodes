from types import SimpleNamespace

import bpy
import nd2
import numpy as np
import pytest

from microscopynodes.file_to_array.sources import Nd2Loader, get_loader, open_source_array


class Reader:
    """Follow ND2File's frame layout without requiring a sample download."""
    is_legacy = False
    attributes = SimpleNamespace(compressionType=None)

    def __init__(self, sizes, frames, names):
        self.sizes = sizes
        self.frames = frames
        self.dtype = frames.dtype
        self.components_per_channel = sizes.get("S", 1)
        self.metadata = SimpleNamespace(channels=[
            SimpleNamespace(channel=SimpleNamespace(name=name)) for name in names
        ])
        self.closed = True
        self.reads = []

    def __enter__(self):
        assert self.closed
        self.closed = False
        return self

    def __exit__(self, *args):
        self.closed = True

    def voxel_size(self):
        return 0.25, 0.5, 1.5

    def read_frame(self, index):
        assert not self.closed
        self.reads.append(index)
        return self.frames[index]


def test_nd2_lazy_frames_and_reload(monkeypatch, tmp_path):
    path = tmp_path / "stack.ND2"
    frames = np.arange(6 * 2 * 4 * 5, dtype="u2").reshape(6, 2, 4, 5)
    reader = Reader(dict(T=2, Z=3, C=2, Y=4, X=5), frames, ["DAPI-1", "DAPI/1"])
    monkeypatch.setattr(nd2, "ND2File", lambda path: reader)
    loader = get_loader(path)
    assert isinstance(loader, Nd2Loader)
    [dataset] = loader.native_options(path)
    from microscopynodes.data_model import DatasetModel
    dataset = DatasetModel(channels=dataset.sources)
    first, second = dataset.channels
    assert first.data._source_array is second.data._source_array
    assert reader.closed and not reader.reads
    assert [first.source_name, second.source_name] == ["DAPI-1", "DAPI/1"]
    dataset.apply_viz_defaults([first.viz])
    assert [first.name, second.name] == ["DAPI_1", "DAPI_1_001"]
    data = second.data
    assert data.unit == 1e-6
    assert data.source_axes_order == "tzcyx" and data.frame_end == 1
    np.testing.assert_allclose(data.affine_matrix.diagonal(), [0.25, 0.5, 1.5, 1])
    restored = type(data).model_validate_json(data.model_dump_json())
    np.testing.assert_array_equal(restored.data[1, 1].compute(), frames[4, 1])
    assert reader.closed and reader.reads == [4]


def test_nd2_rgb_tiles_and_channel_order(monkeypatch):
    frames = np.arange(2 * 3 * 1030 * 3, dtype="u1").reshape(2, 3, 1030, 3)
    reader = Reader(dict(Z=2, Y=3, X=1030, S=3), frames, ["Brightfield"])
    monkeypatch.setattr(nd2, "ND2File", lambda path: reader)
    info = Nd2Loader().metadata("slide.nd2")
    assert info["axes_order"] == "zcyx"
    assert info["ch_names"] == ("Red", "Green", "Blue")
    assert info["array"].chunks[-1] == (1024, 6)
    np.testing.assert_array_equal(info["array"].compute(), frames.transpose(0, 3, 1, 2))
    assert reader.closed


def test_nd2_rejects_positions_before_reading(monkeypatch):
    reader = Reader(dict(P=3, Y=10, X=10), np.empty(0), [])
    monkeypatch.setattr(nd2, "ND2File", lambda path: reader)
    with pytest.raises(ValueError, match="3 positions"):
        open_source_array("positions.nd2")
    assert reader.closed and not reader.reads


@pytest.mark.parametrize("storage", ["IN_RAM", "PATH"])
def test_nd2_blender_import(monkeypatch, tmp_path, storage):
    from microscopynodes.blender_state.streams import pool, stop_streams
    from microscopynodes.io.multiscale import BlockCache
    from .utils import do_load, prep_load

    prep_load()
    frames = np.arange(4 * 8 * 8, dtype="u2").reshape(4, 8, 8)
    reader = Reader(dict(Z=4, Y=8, X=8), frames, ["DAPI (405)"])
    monkeypatch.setattr(nd2, "ND2File", lambda path: reader)
    if storage == "IN_RAM":
        # The synthetic ND2File exists only in this process. Execute the
        # reader's plans here so they can access the mocked frames.
        def read_sync(client, reads):
            return [plan.read(frame, BlockCache(), limit) for plan, frame, limit in reads]

        monkeypatch.setattr(pool, "read_sync", read_sync)
    scene = bpy.context.scene
    try:
        scene.MiN_cache_option = storage
        scene.MiN_cache_path = str(tmp_path)
        scene.MiN_input_file = str(tmp_path / "stack.nd2")
        assert scene.MiN_enable_ui
        assert scene.MiN_axes_order == "zyx"
        assert scene.MiN_channelList[0].name == "DAPI _405_"
        assert not reader.reads
        scene.MiN_channelList[0].volume = True
        do_load()
        assert scene.MiN_reload is not None
        assert reader.closed and set(reader.reads) == set(range(4))
    finally:
        stop_streams()
        scene.MiN_input_file = ""
