from math import prod
from types import SimpleNamespace

import h5py
import numpy as np
import pytest
import zarr

from microscopynodes.io.readers import get_loader
from microscopynodes.io.readers.chunks import MAX_BLOCK_BYTES, TARGET_BLOCKS, read_chunks
from microscopynodes.streaming.multiscale import Frustum, Level, plan_view
from microscopynodes.streaming.reader_process import ReaderPool


def test_read_limits():
    native = (1, 2, 8, 8, 8)
    assert read_chunks((2, 8, 32, 32, 32), native, 2, "ctzyx") == native
    shape = (2, 8, 4096, 4096, 4096)
    block = read_chunks(shape, native, 2, "ctzyx")
    assert block[:2] == native[:2]
    assert prod(block) * 2 <= MAX_BLOCK_BYTES
    limited = read_chunks(shape, native, 2, "ctzyx", max_chunks=64)
    assert prod(limited) == 64 * prod(native)
    shards = (1, 2, 24, 40, 56)
    assert read_chunks(shape, native, 2, "ctzyx", shards=shards) == shards
    large = (256, 256, 256)
    assert read_chunks((65536,) * 3, large, 2, "zyx") == large


def test_sparse_bdv_grouped_edge(tmp_path):
    path = tmp_path / "large.h5"
    with h5py.File(path, "w") as file:
        file["s00/resolutions"] = [[1, 1, 1], [2, 2, 2]]
        for level, size in enumerate((4097, 64)):
            data = file.create_dataset(f"t00000/s00/{level}/cells", shape=(size,) * 3,
                                       chunks=(16,) * 3, dtype="u2", fillvalue=7)
            data[-1, -1, -1] = 123
    fine, coarse = get_loader(path).metadata(path)["options"]
    array = fine["array"]
    assert array.npartitions <= TARGET_BLOCKS
    assert coarse["array"].chunksize == (1, 1, 16, 16, 16)
    np.testing.assert_array_equal(array[0, 0, -1, -1, -2:].compute(), [7, 123])


@pytest.mark.parametrize("version", [2, 3])
def test_grouped_zarr_preview(tmp_path, version):
    path = tmp_path / "example.zarr"
    group = zarr.open_group(path, mode="w", zarr_format=version)
    options = dict(shards=(1, 1, 32, 64, 64)) if version == 3 else {}
    array = group.create_array("0", shape=(2, 2, 32, 256, 256), chunks=(1, 1, 2, 4, 4),
                               dtype="u2", **options)
    array[1, 1, 17, 103, 105] = 123
    axes = [dict(name=a, type={"t": "time", "c": "channel"}.get(a, "space")) for a in "tczyx"]
    scale = dict(axes=axes, datasets=[dict(path="0", coordinateTransformations=[
        dict(type="scale", scale=[1.] * 5)])])
    if version == 3:
        group.attrs["ome"] = dict(version="0.5", multiscales=[scale])
    else:
        group.attrs["multiscales"] = [dict(scale, version="0.4")]
    [model] = get_loader(path).native_options(path)
    data = model.sources[1]
    source = data._source_array
    assert source.npartitions == TARGET_BLOCKS
    assert source.chunksize[:2] == (1, 1)
    if version == 3:
        assert all(s % b == 0 for s, b in zip(array.shards, source.chunksize))
        assert prod(source.chunksize) < prod(array.shards)
    restored = type(data).model_validate_json(data.model_dump_json())
    assert restored._source_array.chunks == source.chunks
    level = Level.from_channel(restored, restored)
    clip = np.diag([4., 4., 4., 1.])
    clip[:3, 3] = -4 * np.array([105, 103, 17])
    plan = plan_view([level], Frustum(clip), 1 << 20)
    assert len(plan.blocks) == 1
    pool = ReaderPool()
    try:
        [result] = pool.read_sync(SimpleNamespace(registration=1), [(plan, 1, 0)])
        assert result[tuple(np.array([105, 103, 17]) - plan.lo)] == 123
        assert np.count_nonzero(result) == 1
    finally:
        pool.close()


def test_remote_thin_blocks():
    shape = (7, 231, 356, 378)
    chunks = (64, 1, 64, 64)
    assert read_chunks(shape, chunks, 2, "czyx") == chunks
    assert read_chunks(shape, chunks, 2, "czyx", remote=True) == (64, 8, 64, 64)
    assert read_chunks(shape, chunks, 4, "czyx", remote=True) == (64, 4, 64, 64)
    assert read_chunks(shape, chunks, 2, "czyx", remote=True, max_chunks=2) == (64, 2, 64, 64)
    assert read_chunks(shape, chunks, 2, "czyx", remote=True, shards=(64, 8, 64, 64)) == chunks
    assert read_chunks((100, 100, 100), (16, 16, 16), 1, "xyz", remote=True) == (16, 16, 16)
    assert read_chunks((80, 2, 120, 110, 40), (1, 1, 64, 64, 1), 2,
                       "tcyxz", remote=True) == (1, 1, 64, 64, 8)
