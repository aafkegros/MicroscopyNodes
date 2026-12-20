"""Named child objects share a holder, not their channel trees or materials."""
import bpy
import pytest
from nodebpy import geometry as g

import microscopynodes as micn
from microscopynodes.blender_state import streams
from .test_dataset_state import sources


@pytest.mark.parametrize("storage", ["IN_RAM", "PATH"])
def test_named_volume_and_mesh(sources, storage):
    ds = micn.Dataset(cache_option=storage, cache_path=sources[0].parent)
    objects = ds.objects
    assert not objects
    with ds.volume("Fluorescence") as first:
        a = first.import_grid(micn.Source(sources[0], name="DNA"))
        dna = first.add_channel("Signal", grid=a.o.grid)
    with ds.volume("EM") as second:
        b = second.import_grid(ds.sources["DNA"])
        em = second.add_channel("Signal", grid=b.o.grid, shader=micn.VolumeShader(emission=False))
    with ds.mesh("Annotations") as mesh:
        grid = mesh.read_grid(em)
        outline = mesh.add_channel("Outline", mesh=g.GridToMesh(grid=grid).o.mesh)
    assert set(objects) == {"EM", "Annotations", "Fluorescence"}
    assert not ds.volume.exists and not ds.surface.exists and not ds.labelmask.exists
    assert first.is_volume and second.is_volume and not mesh.is_volume
    assert first.node_tree != second.node_tree and first.material != second.material
    assert dna.identifier != em.identifier and dna.shader.emission and not em.shader.emission
    assert outline.mesh.node.id_data == mesh.node_tree
    assert grid.node.inputs["Name"].default_value == "Signal"
    assert set(ds.sources["DNA"].import_nodes) == {a.node, b.node}
    if storage == "IN_RAM":
        stream = streams.stream_for_holder(ds.holder.object)
        stream.sync_imports()
        assert len(stream.channels) == 1
        assert set(stream.channels[0].nodes) == {a.node, b.node}
    with ds.volume("Fluorescence") as same:
        assert same.object == first.object
        same.add_channel("Copy", grid=same.bundle["Signal"].grid)
    assert "Copy" in first.bundle and "Copy" not in second.bundle
    assert len(ds.objects) == 3


def test_mapping_follows_blender(sources):
    ds = micn.Dataset()
    attached = micn.Dataset.from_holder(ds.holder.object)
    live = attached.objects
    with ds.mesh("Annotations") as mesh:
        entry = mesh.add_channel("Cube", mesh=g.Cube().o.mesh)
    original = live["Annotations"]
    key = entry.identifier
    mesh.object.name = "Renamed"
    assert "Annotations" not in live
    assert live["Renamed"].bundle["Cube"].identifier == key
    assert original.object == mesh.object and original.object.name == "Renamed"
    with pytest.raises(TypeError, match="volume"):
        with ds.volume("Renamed"):
            pass
    with pytest.raises(ValueError, match="name"):
        with ds.mesh("  "):
            pass
    assert len(live) == 1
    obj = original.object
    obj.parent = None
    assert not original.exists and not live
    obj.parent = ds.holder.object
    assert original.exists and "Renamed" in live
    bpy.data.objects.remove(obj, do_unlink=True)
    assert not original.exists and not live


def test_named_imports_reserve_slots_and_keep_default_recipes_separate(sources):
    ds = micn.Dataset()
    with ds.volume("Volume detail") as custom:
        imported = custom.import_grid(micn.Source(sources[0], name="A"))
        channel = custom.add_channel("Raw", grid=imported.o.grid)
    channel.shader.opacity = .23
    attached = micn.Dataset.from_holder(ds.holder.object)
    source = attached.add_channel(micn.Source(sources[1], name="B"))
    assert source.identifier != attached.sources["A"].identifier
    assert set(ds.volume.bundle) == {"B"}
    assert set(custom.bundle) == {"Raw"}
    assert channel.shader.opacity == pytest.approx(.23)
    assert ds.objects[ds.volume.object.name].object == ds.volume.object
    assert len(ds.objects) == 2


def test_named_reopen_and_reload(sources, tmp_path):
    model = micn.DatasetModel.from_file(sources[0], cache_option="PATH", cache_path=tmp_path)
    ds = micn.load(model)
    with ds.volume("EM") as custom:
        imported = custom.import_grid(next(iter(ds.sources.values())))
        signal = custom.add_channel("Density", grid=imported.o.grid)
        signal.shader.opacity = .31
        imported.node.inputs["Include"].default_value = False
        custom.object.scale = (2, 2, 2)
    identifier = signal.identifier
    custom.object.name = "Renamed"
    ds.volume.object.name = "Original"
    holder_name = ds.holder.object.name
    path = str(tmp_path / "named.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    restored = micn.Dataset.from_holder(bpy.data.objects[holder_name])
    assert set(restored.objects) == {"Original", "Renamed"}
    assert restored.volume.object.name == "Original"
    with restored.volume("Renamed") as reopened:
        current = reopened.bundle["Density"]
        assert current.identifier == identifier
        frame = current.shader.frame
    model.channels[0].viz.opacity = .7
    restored.set_state(model, update_data=False)
    restored.set_state(model)
    assert current.identifier == identifier and current.shader.frame == frame
    assert current.shader.opacity == pytest.approx(.31) and not current.included
    assert tuple(reopened.object.scale) == (2, 2, 2)
    assert next(iter(restored.volume.bundle.values())).shader.opacity == pytest.approx(.7)
    assert len(next(iter(restored.sources.values())).import_nodes) == 2


def test_named_placement_and_gui_channel(sources):
    ds = micn.Dataset()
    with ds.volume("A") as first:
        a = first.import_grid(micn.Source(sources[0], name="DNA"))
        first.add_channel("DNA", grid=a.o.grid)
    matrix = first.node_tree.nodes["channel_affine_ch_id0"]
    before = matrix.inputs[12].default_value
    source = micn.Source(sources[1], name="B")
    source.affine[0][3] -= 50
    ds.add_channel(source)
    assert matrix.inputs[12].default_value == pytest.approx(before + 50)
    bpy.context.view_layer.objects.active = first.object
    assert bpy.ops.microscopynodes.add_empty_channel() == {"FINISHED"}
    assert "Channel 1" in first.bundle and "Channel 1" not in ds.volume.bundle


def test_named_object_example(example):
    result = example("named_objects")
    objects = result["objects"]
    assert set(objects) == {"Fluorescence", "Membrane", "Annotations"}
    assert objects["Membrane"].bundle["Signal"].shader.opacity == pytest.approx(.25)
    assert objects["Fluorescence"].bundle["Signal"].shader.opacity != pytest.approx(.25)
    assert objects["Annotations"].bundle["Nucleus"].inputs["Threshold"].value == pytest.approx(.45)


def test_mapping_resolves_exact_blender_child(sources):
    ds = micn.Dataset()
    with ds.surface() as surface:
        surface.add_channel("Cells", mesh=g.Cube().o.mesh)
    original = surface.object
    duplicate = original.copy()
    duplicate.name = "Second surface"
    bpy.context.collection.objects.link(duplicate)
    assert set(ds.objects) == {original.name, duplicate.name}
    for child in (original, duplicate):
        assert ds.objects[child.name].object == child
    other = micn.Dataset()
    with other.mesh(duplicate.name) as independent:
        assert independent.object.name != duplicate.name
        assert other.objects[independent.object.name].object == independent.object
        assert duplicate.name not in other.objects
