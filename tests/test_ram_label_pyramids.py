"""End-to-end checks for native input budgeting and independent mesh safety."""
import bpy
import numpy as np
import pytest
import zarr

import microscopynodes as micn
from microscopynodes.streaming import handlers
from microscopynodes.ui.preferences import addon_preferences
from .test_dataset_state import sources


def pyramid(path, dtype, *, fragmented=False):
    """Two channels in one oversized backing chunk at each level."""
    group = zarr.open_group(path, mode="w", zarr_format=2)
    datasets = []
    for i, size in enumerate((96, 48)):
        a = np.zeros((2, size, size, size), dtype)
        a[:, size//4:3*size//4, size//4:3*size//4, size//4:3*size//4] = 7
        if fragmented and not i:
            a[1] = np.indices(a.shape[1:], dtype="u1").sum(axis=0) % 2 + 1
        group.create_array(f"s{i}", data=a, chunks=a.shape)
        datasets.append(dict(path=f"s{i}", coordinateTransformations=[
            dict(type="scale", scale=[1, *([2**i] * 3)])]))
    axes = [dict(name="c", type="channel"),
            *(dict(name=axis, type="space", unit="micrometer") for axis in "zyx")]
    group.attrs["multiscales"] = [dict(version="0.4", axes=axes, datasets=datasets)]
    return path


def stream_for(ds):
    return handlers.stream_for_holder(ds.holder.object)


@pytest.mark.parametrize("dtype", ["u1", "u2", "u4", "f4", "u8"])
def test_native_boundary(sources, tmp_path, dtype):
    path = pyramid(tmp_path / "input.zarr", dtype)
    ds = micn.Dataset()
    with ds.multichannel("Same samples") as obj:
        obj.import_grid(path, channel=1)
        obj.import_labelmask(path, channel=1)
    stream = stream_for(ds)
    assert handlers._demand(stream) == 1
    exact = 96**3 * np.dtype(dtype).itemsize
    for channel in stream.channels:
        assert channel.static_level.block_bytes == 2 * exact
        for budget, level in [(exact, "s0"), (exact - 1, "s1"), (exact, "s0")]:
            channel.plan(None, 0, budget)
            selection = channel.pending[2].level.name if channel.pending else channel.key[1]
            assert selection == level


def test_rebalance_from_live_nodes(sources, tmp_path, monkeypatch):
    prefs = addon_preferences()
    monkeypatch.setattr(prefs, "ram_limit_mib", 2)
    path = pyramid(tmp_path / "mixed.zarr", "u1")
    ds = micn.Dataset()
    with ds.multichannel("Mixed") as obj:
        grid = obj.import_grid(path, channel=0)
        mask = obj.import_labelmask(path, channel=1)
    stream = stream_for(ds)

    def check(expected):
        handlers._refresh_scene(bpy.context.scene)
        assert [c.key[1] for c in stream.channels if c.enabled] == expected
        assert all(not c.error for c in stream.channels)

    check(["s0", "s0"])
    other = micn.Dataset()
    with other.multichannel("Other") as obj:
        extra = obj.import_labelmask(path, channel=1)
    check(["s1", "s1"])
    assert stream_for(other).channels[0].key[1] == "s0"
    mask.i.include.socket.default_value = False
    check(["s0"])
    mask.i.include.socket.default_value = True
    check(["s1", "s1"])
    extra.i.include.socket.default_value = False
    check(["s0", "s0"])
    prefs.ram_limit_mib = 1
    check(["s1", "s1"])
    assert "streaming data budget" in stream.channels[1].scale_label
    assert tuple(mask.node.inputs["Voxel Size"].default_value) == (2.,)*3
    assert grid.node.inputs["Size X"].default_value == 48


@pytest.mark.parametrize("backend", ["zmesh", "openvdb"])
def test_complexity_falls_back_only_for_fragmented_mesh(sources, tmp_path, backend):
    path = pyramid(tmp_path / "safety.zarr", "u1", fragmented=True)
    ds = micn.Dataset()
    with ds.multichannel("Masks") as obj:
        obj.import_labelmask(path, channel=0, mesher=backend)
        obj.import_grid(path, channel=1)
        mask = obj.import_labelmask(path, channel=1, mesher=backend)
    compact, grid, fragmented = stream_for(ds).channels
    assert compact.key[1] == grid.key[1] == "s0"
    assert fragmented.key[1] == "s1"
    assert "mesh safety limit" in fragmented.scale_label
    assert mask.node.inputs["Holder"].default_value.data.polygons


def test_restart_draw_does_not_assign_uuids(sources, tmp_path):
    path = pyramid(tmp_path / "restart.zarr", "u1")
    ds = micn.Dataset()
    with ds.multichannel("Labels") as obj:
        obj.import_labelmask(path, channel=1)
    holder, child = ds.holder.object, obj.object
    handlers.stop_streams()
    for item in (holder, child):
        item.pop("_databpy_uuid", None)
    assert handlers.can_restart_reader(bpy.context)
    assert all("_databpy_uuid" not in item for item in (holder, child))


@pytest.mark.parametrize("backend", [None, "zmesh", "openvdb"])
def test_storage_roundtrip(sources, tmp_path, backend, monkeypatch):
    monkeypatch.setattr(addon_preferences(), "label_mesher", "auto")
    path = pyramid(tmp_path / "storage.zarr", "u1")
    ds = micn.Dataset()
    with ds.multichannel("Labels") as obj:
        mask = obj.import_labelmask(path, name="Mask", channel=1, mesher=backend)
    assert mask.node.inputs["Mesher"].default_value == (backend or "openvdb")
    mask.update_storage(cache_option="PATH", cache_path=tmp_path)
    assert mask.node.inputs["Mesher"].default_value == (backend or "zmesh")
    if backend:
        # Preset-only caches saved before literal meshing controls.
        mask.node.pop("_MiN_mesh_parameters", None)
    files = {f: f.stat().st_mtime_ns for f in tmp_path.rglob("*.obj")}
    assert len(files) == 1
    holder = ds.holder.object.name
    scene = str(tmp_path / "storage.blend")
    bpy.ops.wm.save_as_mainfile(filepath=scene, relative_remap=False)
    bpy.ops.wm.open_mainfile(filepath=scene, load_ui=False)
    ds = micn.Dataset.from_holder(bpy.data.objects[holder])
    mask = ds.objects["Labels"].sources["Mask"]
    assert mask.applied_settings.mesher == backend
    assert not mask.is_ram
    mask.update_storage(cache_option="IN_RAM", resolution="dynamic")
    assert mask.node.inputs["Mesher"].default_value == (backend or "openvdb")
    assert mask.node.inputs["Holder"].default_value.data.polygons
    mask.update_storage(cache_option="PATH", cache_path=tmp_path)
    assert {f: f.stat().st_mtime_ns for f in tmp_path.rglob("*.obj")} == files
