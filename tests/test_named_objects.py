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
    with ds.multichannel("Fluorescence") as first:
        a = first.import_grid(sources[0], name="DNA")
        dna = first.add_channel("Signal", grid=a.o.grid)
    with ds.multichannel("EM") as second:
        b = second.import_grid(sources[0], name="DNA")
        em = second.add_channel("Signal", grid=b.o.grid, shader=micn.VolumeShader(emission=False))
    with ds.multichannel("Annotations") as mesh:
        grid = mesh.read_grid(em)
        outline = mesh.add_channel("Outline", mesh=g.GridToMesh(grid=grid).o.mesh)
    assert set(objects) == {"EM", "Annotations", "Fluorescence"}
    assert not ds.volume.exists and not ds.surface.exists and not ds.labelmask.exists
    assert all(obj.object.type == "MESH" for obj in objects.values())
    assert first.node_tree != second.node_tree and first.material != second.material
    assert dna.identifier != em.identifier and dna.shader.emission and not em.shader.emission
    assert outline.mesh.node.id_data == mesh.node_tree
    assert grid.node.inputs["Name"].default_value == "Signal"
    assert first.sources["DNA"].node == a.node and second.sources["DNA"].node == b.node
    if storage == "IN_RAM":
        stream = streams.stream_for_holder(ds.holder.object)
        stream.sync_imports()
        assert {node for channel in stream.channels for node in channel.nodes} == {a.node, b.node}
    with ds.multichannel("Fluorescence") as same:
        assert same.object == first.object
        same.add_channel("Copy", grid=same.channels["Signal"].grid)
    assert "Copy" in first.channels and "Copy" not in second.channels
    assert len(ds.objects) == 3


def test_mixed_example(example):
    result = example("mixed_channels")
    cells = result["cells"]
    bpy.context.view_layer.update()
    evaluated = cells.object.evaluated_get(bpy.context.evaluated_depsgraph_get())
    geometry = evaluated.evaluated_geometry()
    assert geometry.volume is not None
    assert len(geometry.mesh.vertices) > 0
    assert "Outline" in geometry.mesh.attributes
    assert cells.channels["Outline"].inputs["Threshold"].value == pytest.approx(.45)


@pytest.mark.parametrize("mesh_first", [False, True])
def test_mixed_channels(sources, tmp_path, mesh_first):
    ds = micn.Dataset(cache_option="PATH", cache_path=tmp_path)
    with ds.multichannel("Cells") as obj:
        raw = obj.import_grid(sources[0], name="DNA")
        if mesh_first:
            first = obj.add_channel("Mesh", mesh=g.Cube().o.mesh)
            first.visible = False
        obj.add_channel("Grid", grid=raw.o.grid)
        if mesh_first:
            assert not first.visible
            first.visible = True
        else:
            obj.add_channel("Mesh", mesh=g.Cube().o.mesh)
    bpy.context.view_layer.update()
    evaluated = obj.object.evaluated_get(bpy.context.evaluated_depsgraph_get())
    assert len(evaluated.data.vertices) == 8  # Only the cube, no extra volume bounds.
    grid = obj.channels["Grid"]
    mesh = obj.channels["Mesh"]
    assert isinstance(grid, micn.VolumeChannel) and isinstance(mesh, micn.MeshChannel)
    assert grid.shader.material == mesh.shader.material
    output = obj.material.node_tree.nodes["Material Output"]
    vol = output.inputs["Volume"].links[0].from_node
    surf = output.inputs["Surface"].links[0].from_node
    assert vol != surf and vol.location.x + vol.width < surf.location.x
    assert vol.inputs[grid.shader_slot].links[0].from_node == grid.shader.microscopy_shading
    assert surf.inputs[mesh.shader_slot].links[0].from_node == mesh.shader.filter
    assert mesh.shader.principled.location_absolute.y > grid.shader.microscopy_shading.location_absolute.y + 800
    grid.visible = False
    mesh.shader.emission = False
    assert mesh.visible and not grid.visible and grid.shader.emission
    with ds.multichannel("Cells") as same:
        same.replace_channel("Mesh", mesh=g.Cube().o.mesh)
        same.replace_channel("Grid", grid=grid.grid)
    assert len(vol.inputs) == len(surf.inputs) == 1
    with obj.edit() as same:
        same.add_channel("Second mesh", mesh=g.Cube().o.mesh)
        assert len(surf.inputs) == 2 and len(vol.inputs) == 1
        same.add_channel("Second grid", grid=grid.grid)
        same.add_channel("Third grid", grid=grid.grid)
    assert len(vol.inputs) == 3 and len(surf.inputs) == 2
    assert surf.node_tree.name.startswith("Add Shaders (Mixed Surface)")
    holder = ds.holder.object.name
    path = str(tmp_path / "mixed.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    restored = micn.Dataset.from_holder(bpy.data.objects[holder]).objects["Cells"]
    assert isinstance(restored.channels["Grid"], micn.VolumeChannel)
    assert isinstance(restored.channels["Mesh"], micn.MeshChannel)
    assert not restored.channels["Grid"].visible and restored.channels["Mesh"].visible
    assert not restored.channels["Mesh"].shader.emission
    assert restored.channels["Third grid"].shader_slot == 2
    assert restored.channels["Second mesh"].shader_slot == 1


def test_recipe_uses_free_shader_row(sources):
    ds = micn.Dataset(sources[0])
    with ds.volume() as obj:
        original, = obj.channels.values()
        custom = obj.add_channel("Custom", grid=original.grid)
    with ds.volume() as volume:
        micn.recipes.volume(volume, sources[1], name="Signal")
    signal = obj.channels["Signal"]
    assert signal.shader_slot != custom.shader_slot
    a = custom.shader.microscopy_shading.location_absolute
    b = signal.shader.microscopy_shading.location_absolute
    assert abs(a.y - b.y) >= 900


def test_mixed_recipe_slicing_and_edits(sources):
    from nodebpy import shader as s
    from microscopynodes.nodes.shader import SliceCube

    model = micn.DatasetModel.from_file(sources[0])
    model.slice_cube_mode = "SHADER"
    ds = micn.Dataset(model)
    signal, = ds.volume.channels.values()
    with ds.multichannel("volume") as obj:
        outline = obj.add_channel("Outline", mesh=g.GridToMesh(grid=signal.grid).o.mesh)
    output = obj.material.node_tree.nodes["Material Output"]
    paths = [output.inputs[key] for key in ("Surface", "Volume")]

    def check_slicing():
        slicers = [path.links[0].from_node for path in paths]
        assert slicers[0] != slicers[1]
        assert all(node.node_tree == SliceCube.create_group() for node in slicers)
        assert abs(slicers[0].location_absolute.y - slicers[1].location_absolute.y) > 400
        return [node.inputs["Shader"].links[0].from_node for node in slicers]

    combiners = check_slicing()
    with outline.shader.edit() as edit:
        edit.output = s.Emission(color=edit.color).o.emission
    with signal.shader.edit() as edit:
        edit.output = s.VolumeAbsorption(color=edit.color, density=edit.alpha).o.volume
    model.slice_cube_mode = "GEOMETRY"
    ds.update(model, update_data=False)
    assert [path.links[0].from_node for path in paths] == combiners
    model.slice_cube_mode = "SHADER"
    ds.update(model)
    assert check_slicing() == combiners
    assert outline.shader.filter.inputs["Shader"].links[0].from_node.type == "EMISSION"
    assert combiners[1].inputs[signal.shader_slot].links[0].from_node.type == "VOLUME_ABSORPTION"


def test_mapping_follows_blender(sources):
    ds = micn.Dataset()
    attached = micn.Dataset.from_holder(ds.holder.object)
    live = attached.objects
    with ds.multichannel("Annotations") as mesh:
        entry = mesh.add_channel("Cube", mesh=g.Cube().o.mesh)
    original = live["Annotations"]
    key = entry.identifier
    mesh.object.name = "Renamed"
    assert live["Annotations"].object == mesh.object and "Renamed" not in live
    mesh.gn_mod.name = "[Microscopy Nodes Renamed]"
    assert original.local_name == "Renamed"
    assert "Annotations" not in live
    assert live["Renamed"].channels["Cube"].identifier == key
    assert original.object == mesh.object and original.object.name == "Renamed"
    with ds.multichannel("Renamed") as reopened:
        assert reopened.object == original.object
    with pytest.raises(ValueError, match="name"):
        with ds.multichannel("  "):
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
    with ds.multichannel("Volume detail") as custom:
        imported = custom.import_grid(sources[0], name="A")
        channel = custom.add_channel("Raw", grid=imported.o.grid)
    channel.shader.opacity = .23
    attached = micn.Dataset.from_holder(ds.holder.object)
    with attached.volume() as volume:
        source = micn.recipes.volume(volume, sources[1], name="B").import_node
    assert source.node["_MiN_source_id"] != custom.sources["A"].node["_MiN_source_id"]
    assert set(ds.volume.channels) == {"B"}
    assert set(custom.channels) == {"Raw"}
    assert channel.shader.opacity == pytest.approx(.23)
    assert ds.objects["volume"].object == ds.volume.object
    assert len(ds.objects) == 2


def test_named_reopen_and_reload(sources, tmp_path):
    model = micn.DatasetModel.from_file(sources[0], cache_option="PATH", cache_path=tmp_path)
    ds = micn.Dataset(model)
    with ds.multichannel("EM") as custom:
        imported = custom.import_grid(model.channels[0].source)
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
    assert set(restored.objects) == {"volume", "EM"}
    assert restored.objects["EM"].object.name == "Renamed"
    assert restored.volume.object.name == "Original"
    with restored.multichannel("EM") as reopened:
        current = reopened.channels["Density"]
        assert current.identifier == identifier
        frame = current.shader.frame
    model.channels[0].viz.opacity = .7
    restored.update(model, update_data=False)
    restored.update(model)
    assert current.identifier == identifier and current.shader.frame == frame
    assert current.shader.opacity == pytest.approx(.31) and not current.included
    assert tuple(reopened.object.scale) == (2, 2, 2)
    assert next(iter(restored.volume.channels.values())).shader.opacity == pytest.approx(.7)
    assert len(restored.volume.sources) == len(reopened.sources) == 1


def test_named_placement_and_gui_channel(sources):
    ds = micn.Dataset()
    with ds.multichannel("A") as first:
        a = first.import_grid(sources[0], name="DNA")
        first.add_channel("DNA", grid=a.o.grid)
    translation = a.i.affine_xt.socket
    before = translation.default_value
    source = micn.SourceModel.from_file(sources[1], name="B")
    source.affine[0][3] -= 50
    with ds.volume() as volume:
        micn.recipes.volume(volume, source)
    assert translation.default_value == pytest.approx(before + 50)
    bpy.context.view_layer.objects.active = first.object
    assert bpy.ops.microscopynodes.add_empty_channel() == {"FINISHED"}
    assert "Channel 1" in first.channels and "Channel 1" not in ds.volume.channels


def test_named_object_example(example):
    result = example("named_objects")
    objects = result["objects"]
    assert set(objects) == {"Fluorescence", "Membrane", "Annotations"}
    assert objects["Membrane"].channels["Signal"].shader.opacity == pytest.approx(.25)
    assert objects["Fluorescence"].channels["Signal"].shader.opacity != pytest.approx(.25)
    assert objects["Annotations"].channels["Nucleus"].inputs["Threshold"].value == pytest.approx(.45)
    membrane = objects["Membrane"].channels["Signal"].import_node
    assert membrane.node == result["raw"].node
    reader = streams.stream_for_holder(result["ds"].holder.object)
    data = next(c.channel.data for c in reader.channels if membrane.node in c.nodes)
    assert data.source == membrane.path
    assert data.data.compute() == pytest.approx(result["membrane"] ** 2)
    assert membrane.affine[0, 3] == 1 and result["nucleus"].affine[0, 3] == 0


def test_mapping_resolves_exact_blender_child(sources):
    ds = micn.Dataset()
    with ds.surface() as surface:
        surface.add_channel("Cells", mesh=g.Cube().o.mesh)
    original = surface.object
    duplicate = original.copy()
    duplicate.name = "Second surface"
    bpy.context.collection.objects.link(duplicate)
    with pytest.raises(ValueError, match="Duplicate dataset-local name"):
        ds.objects["surface"]
    duplicate.modifiers[0].name = "[Microscopy Nodes Second surface]"
    assert set(ds.objects) == {"surface", "Second surface"}
    assert ds.objects["surface"].object == original
    assert ds.objects["Second surface"].object == duplicate
    other = micn.Dataset()
    with other.multichannel("Second surface") as independent:
        assert independent.object.name != duplicate.name
        assert other.objects["Second surface"].object == independent.object
        assert ds.objects["Second surface"].object == duplicate


@pytest.mark.parametrize("key", ["volume", "surface", "labelmask"])
def test_default_handles_are_local_aliases(sources, key):
    a, b = micn.Dataset(), micn.Dataset()
    for ds in (a, b):
        handle = getattr(ds, key)
        assert not handle.exists and not handle.channels and not ds.objects
        with ds.multichannel(key) as obj:
            assert obj is handle and ds.objects[key] is obj
            assert obj.local_name == key
            assert obj.gn_mod.name == f"[Microscopy Nodes {key}]"
            assert not obj.channels
            assert not list(obj.sources)
            if key != "volume":
                channel = obj.add_channel("Custom", mesh=g.Cube().o.mesh)
                assert not channel.inputs and not channel.shader.color_lut.inputs["Fac"].is_linked
        with handle() as same:
            assert same is obj
        assert list(ds.objects) == [key]

    assert a.objects[key].object.name != b.objects[key].object.name
    assert a.objects[key].object != b.objects[key].object
    first = a.objects[key].object
    first.name = "Display name"
    assert a.objects[key].object == first
    a.objects[key].gn_mod.name = "[Microscopy Nodes Custom tree]"
    assert not getattr(a, key).exists
    assert a.objects["Custom tree"].object == first
    assert b.objects[key].exists
    with getattr(a, key)() as new:
        assert new.object != first and not new.channels


def test_modifier_keys_are_independent_of_object_and_frame_names(sources):
    ds = micn.Dataset()
    cube = ds.slicecube.object
    axes = ds.axes.object
    with ds.multichannel("channels") as obj:
        obj.object.name = "Display name"
        obj._gn_frame().name = "[Channels Frame]"
    attached = micn.Dataset.from_holder(ds.holder.object)
    assert attached.objects["channels"].object == obj.object
    for name in ("slicecube", "Axes detail", "surface detail"):
        with attached.multichannel(name) as mesh:
            assert attached.objects[name].object == mesh.object
    assert attached.slicecube.object == cube and attached.axes.object == axes
    assert not attached.surface.exists


def test_moving_a_default_recipe_to_a_custom_key(sources):
    model = micn.DatasetModel.from_file(sources[0])
    ds = micn.Dataset(model)
    original = ds.volume.object
    name = next(iter(ds.volume.channels))
    live = ds.volume.channels
    saved = live[name]
    before = saved.identifier
    branch = saved.shader
    branch.opacity = .29
    with pytest.raises(ReferenceError):
        with branch.edit() as edit:
            edit.color = edit.color
            ds.volume.gn_mod.name = "[Microscopy Nodes Archive]"
    assert not ds.volume.exists and ds.objects["Archive"].object == original
    assert not live
    with pytest.raises(ReferenceError):
        _ = saved.name
    with pytest.raises(ReferenceError):
        _ = branch.material
    archived = ds.objects["Archive"].channels[name]
    model.channels[0].viz.opacity = .8
    ds.update(model)
    assert ds.volume.object != original
    assert live[name].identifier != before
    with pytest.raises(ReferenceError):
        branch.opacity = .45
    with pytest.raises(ReferenceError):
        saved.visible = False
    with pytest.raises(ReferenceError):
        _ = saved.import_node
    assert live[name].visible and archived.visible
    assert ds.volume.channels[name].shader.opacity == pytest.approx(.8)
    assert archived.shader.opacity == pytest.approx(.29)
    assert archived.included and archived.import_node.path == ds.volume.channels[name].import_node.path
    assert archived.identifier == before
    assert archived.identifier != ds.volume.channels[name].identifier


def test_sources_are_individual_tree_instances(sources):
    ds = micn.Dataset()
    with ds.multichannel("First") as first:
        a = first.import_grid(sources[0], name="DNA")
    with ds.multichannel("Second") as second:
        b = second.import_grid(sources[0], name="DNA")
    assert first.sources["DNA"].node == a.node
    assert second.sources["DNA"].node == b.node != a.node
    assert not ds.volume.sources
    assert a.path == b.path and not first.channels and not second.channels

    # A lookup targets exactly this tree, even when both labels are identical.
    live = micn.Dataset.from_holder(ds.holder.object).objects["Second"].sources
    target = live["DNA"]
    assert target.update_source(micn.SourceModel.from_file(sources[1], name="DNA")) is target
    assert live["DNA"].node == b.node and b.path == str(sources[1])
    assert first.sources["DNA"].path == str(sources[0])
    b.node.label = "Signal"
    assert list(live) == ["Signal"]
    second.node_tree.nodes.remove(b.node)
    assert not live and first.sources["DNA"].node == a.node


def test_saved_input_cannot_write_to_reused_path(sources):
    ds = micn.Dataset()
    with ds.surface() as mesh:
        cube = g.Cube()
        entry = mesh.add_channel("Cells", mesh=cube.o.mesh)
        old = entry.expose_input("Size", cube.i.size)
    mesh.object.name = "Display name"
    old.value = (2., 2., 2.)
    mesh.gn_mod.name = "[Microscopy Nodes Archive]"
    with pytest.raises(ReferenceError):
        old.value = (3., 3., 3.)
    with ds.surface() as new:
        cube = g.Cube()
        fresh = new.add_channel("Cells", mesh=cube.o.mesh).expose_input("Size", cube.i.size)
    assert fresh.identifier == old.identifier
    with pytest.raises(ReferenceError):
        old.value = (4., 4., 4.)
    assert tuple(fresh.value) == (1., 1., 1.)
    assert tuple(ds.objects["Archive"].channels["Cells"].inputs["Size"].value) == (2., 2., 2.)


def test_bundle_follows_edits_but_channel_stays_on_original_socket(sources):
    ds = micn.Dataset()
    live = ds.surface.channels
    with ds.surface() as mesh:
        channel = mesh.add_channel("Cells", mesh=g.Cube().o.mesh)
        mesh.node_tree.nodes["Channel Bundle"].bundle_items[0].name = "Renamed"
        assert list(live) == ["Renamed"] and channel.name == "Renamed"
        mesh.replace_channel("Renamed", mesh=g.Cube().o.mesh)
        assert channel.mesh.socket == live["Renamed"].mesh.socket
    mesh.gn_mod.node_group = mesh.node_tree.copy()
    with pytest.raises(ReferenceError):
        _ = channel.mesh
    current = live["Renamed"]
    bundle = mesh.node_tree.nodes["Channel Bundle"]
    bundle.bundle_items.remove(bundle.bundle_items[0])
    with pytest.raises(ReferenceError):
        _ = current.shader.material
    assert not live
