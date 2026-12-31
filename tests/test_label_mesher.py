"""Both label backends, independent of the interactive RAM reader."""
from pathlib import Path

import bpy
import dask.array as da
import numpy as np
import pytest

import microscopynodes as micn
from microscopynodes.ui.preferences import addon_preferences
from microscopynodes.io.cache.labelmask import LabelmaskIO
from microscopynodes.io.mesher import LabelMesher
from microscopynodes.importing.preparation import SourceImport
from microscopynodes.streaming.multiscale import BlockCache, Level, plan_view


@pytest.fixture(autouse=True)
def bundled_modules():
    bpy.utils.expose_bundled_modules()


@pytest.fixture(params=["openvdb", "zmesh"])
def mesher(request):
    return LabelMesher(request.param)


def check_surface(vertices, triangles, quads):
    assert vertices.dtype == np.float32
    volume = 0
    edges = []
    for faces, width in ((triangles, 3), (quads, 4)):
        assert faces.dtype == np.int32 and faces.shape[1:] == (width,)
        assert np.all((faces >= 0) & (faces < len(vertices)))
        edges.extend(zip(faces.ravel(), np.roll(faces, -1, axis=1).ravel()))
        for i in range(1, width - 1):
            a, b, c = vertices[faces[:, [0, i, i+1]]].transpose(1, 0, 2)
            volume += (a * np.cross(b, c)).sum()
    assert volume > 0
    assert sorted(edges) == sorted((b, a) for a, b in edges)


def test_touching_and_disconnected(mesher):
    labels = np.zeros((12, 10, 9), ">u4")
    large = 2**24 + 1
    labels[:4, 1:6, 2:6] = large
    labels[4:8, 1:6, 2:6] = 5
    labels[9:, 7:, 6:] = large
    mesh = mesher.mesh(labels)
    assert mesh.oid.dtype == np.int32
    assert all(a.flags.c_contiguous for a in mesh)
    for faces in (mesh.triangles, mesh.quads):
        assert np.all(mesh.oid[faces] == mesh.oid[faces[:, :1]])
    parts = list(mesher.iter_objects(labels))
    assert {part.oid for part in parts} == {5, large}
    for oid, vertices, triangles, quads in parts:
        check_surface(vertices, triangles, quads)
        points = np.argwhere(labels == oid)
        np.testing.assert_allclose(vertices.min(0), points.min(0) - .5)
        np.testing.assert_allclose(vertices.max(0), points.max(0) + .5)
        np.testing.assert_array_equal(vertices, mesh.vertices[mesh.oid == oid])


def test_ids_and_empty(mesher):
    for bad in (-1, 1.5, np.inf, np.nan, float(2**64), "a"):
        with pytest.raises(ValueError):
            mesher.mesh(np.full((2, 2, 2), bad))
        with pytest.raises(ValueError):
            list(mesher.iter_objects(np.full((2, 2, 2), bad)))
    labels = np.full((3, 3, 3), 2**64 - 1, ">u8")
    assert [part.oid for part in mesher.iter_objects(labels)] == [2**64 - 1]
    with pytest.raises(ValueError, match="int32"):
        mesher.mesh(labels)
    for shape in ((3, 3, 3), (0, 1, 2)):
        empty = np.zeros(shape, bool)
        assert not list(mesher.iter_objects(empty))
        assert [a.shape for a in mesher.mesh(empty)] == [(0, 3), (0, 3), (0, 4), (0,)]


def test_single_extraction_and_many_slots(monkeypatch):
    import openvdb

    calls = []
    grid_type = openvdb.FloatGrid

    class Grid:
        def __init__(self):
            self.grid = grid_type()
            self.copyFromArray = self.grid.copyFromArray

        def convertToQuads(self, iso):
            calls.append(iso)
            return self.grid.convertToQuads(iso)

    monkeypatch.setattr(openvdb, "FloatGrid", Grid)
    labels = np.arange(1, 301, dtype="u2").reshape(10, 10, 3)
    mesh = LabelMesher("openvdb").mesh(labels)
    assert calls == [.5]
    assert len(mesh.quads) == 300 * 6
    np.testing.assert_array_equal(labels[tuple(mesh.vertices.round().astype(int).T)], mesh.oid)


def test_adaptive_faces():
    labels = np.ones((16, 8, 8), "u1")
    labels[8:] = 2
    counts = []
    for detail in range(4):
        parts = list(LabelMesher("openvdb", detail).iter_objects(labels))
        assert len(parts) == 2
        for part in parts:
            check_surface(*part[1:])
            if detail == 1:
                assert len(part.triangles) and len(part.quads)
        counts.append(sum(len(p.triangles) + len(p.quads) for p in parts))
    assert counts == sorted(counts, reverse=True) and counts[0] > counts[-1]


def test_native_label_blocks():
    raw = np.full((3, 4, 9), 2**24 + 1, dtype="u4")
    image = da.from_array(raw, chunks=(2, 3, 4))
    level = Level("native", image, (1,)*3, (0,)*3, raw.nbytes, stride=(2, 1, 1), axes="zyx")
    plan = plan_view([level], None, 1 << 20)
    pixels = plan.read(0, BlockCache(), raw.nbytes, labels=True)
    np.testing.assert_array_equal(pixels, raw.T[::2])
    assert pixels.dtype == raw.dtype


def test_file_backends(tmp_path):
    labels = np.ones((16, 8, 8), "u2")
    labels[8:] = 17
    source = micn.SourceModel.from_array(labels, axes_order="xyz")
    channel = SourceImport.plan(source, slot=0, name="Labels", grid=False, mesh_resolution=0,
                                cache_option="PATH")
    channel.cache_path = str(tmp_path / "source")
    io = LabelmaskIO()
    for backend, detail, directory in (("zmesh", 0, "mask_0"), ("openvdb", 0, "mask_openvdb_0"),
                                       ("openvdb", 1, "mask_openvdb_1")):
        channel.mesher = backend
        channel.mesh_resolution = detail
        constructor, = io.generate_file_constructors(channel)
        assert not io.cached(constructor)
        io.export_ch(channel, [constructor])
        assert io.cached(constructor)
        assert io.get_metadata([constructor]) == {"max": 17}
        path = Path(constructor["template_str"].format(**constructor))
        assert path.parent.name == directory
        ids = []
        widths = set()
        vertices = start = 0
        for line in path.with_suffix(".obj").read_text().splitlines():
            if line.startswith("o "):
                ids.append(line[2:])
                start = vertices
            elif line.startswith("v "):
                vertices += 1
            elif line.startswith("f "):
                face = list(map(int, line.split()[1:]))
                assert start < min(face) <= max(face) <= vertices
                widths.add(len(face))
        assert set(ids) == {"1", "17"}
        assert path.with_suffix(".csv").read_text().splitlines() == ["oid", *ids]
        assert widths == ({3} if backend == "zmesh" else {3, 4} if detail else {4})


def test_cross_slab_bounds():
    labels = np.zeros((101, 100, 54), "u2")
    labels[3:9, 2:6, 50:54] = 4
    mesh = LabelMesher("openvdb").mesh(labels)
    np.testing.assert_array_equal(mesh.vertices.min(0), [2.5, 1.5, 49.5])
    np.testing.assert_array_equal(mesh.vertices.max(0), [8.5, 5.5, 53.5])


def test_backend_policy():
    source = micn.SourceModel.from_array(np.ones((4, 4), "u1"))
    options = dict(slot=0, name="Labels", grid=False, mesh_resolution=0)
    assert SourceImport.plan(source, **options).mesher == "openvdb"
    assert SourceImport.plan(source, **options, cache_option="TEMPORARY").mesher == "zmesh"
    assert SourceImport.plan(source, **options, mesher="zmesh").mesher == "zmesh"
    assert SourceImport.plan(source, **options, cache_option="PATH", mesher="openvdb").mesher == "openvdb"


def test_label_mesher_preference_on_reload(tmp_path, monkeypatch):
    labels = np.zeros((8, 8, 8), "u2")
    labels[1:5, 1:5, 1:5] = 3
    model = micn.DatasetModel.from_labels(labels, channel_names=["Objects"],
                                          cache_option="PATH", cache_path=tmp_path)
    prefs = addon_preferences()
    monkeypatch.setattr(prefs, "label_mesher", "zmesh")
    ds = micn.Dataset(model)

    def template():
        return ds.labelmask.sources["Objects"].node.inputs["template_str"].default_value

    original = template()
    assert "mask_{resolution}" in original
    monkeypatch.setattr(prefs, "label_mesher", "openvdb")
    ds.update(model, update_data=False)
    assert template() == original
    ds.update(model)
    assert "mask_openvdb_{resolution}" in template()
    assert list(tmp_path.rglob("mask_openvdb_0/*.obj"))
    monkeypatch.setattr(prefs, "label_mesher", "zmesh")
    ds.update(model)
    assert template() == original


@pytest.mark.parametrize("backend,preset,parameters", [
    ("openvdb", 1, {"adaptivity": .05}),
    ("zmesh", 2, {"reduction_factor": 60, "max_error": 6}),
    ("zmesh", 0, {"reduction_factor": 0, "max_error": 22}),
])
def test_literal_preset_cache_reuse(tmp_path, backend, preset, parameters):
    source = micn.SourceModel.from_array(np.ones((8, 8, 8), "u2"))
    def cache_path(**kwargs):
        item = SourceImport.plan(source, slot=0, name="Labels", grid=False, mesher=backend,
                                 cache_option="PATH", **kwargs)
        item.cache_path = str(tmp_path / "cache")
        io = LabelmaskIO()
        constructor, = io.generate_file_constructors(item)
        return io._path(constructor)

    assert cache_path(mesh_resolution=preset) == cache_path(mesh_resolution=0, **parameters)
