"""Live channel controls in default trees and scripted graphs."""
import bpy
import pytest
from nodebpy import geometry as g

import microscopynodes as micn
from microscopynodes.blender_state import streams
from .test_dataset_state import sources


def _panels(obj):
    return [item.name for item in obj.node_tree.interface.items_tree if item.item_type == "PANEL"]


def test_scripted_inputs_follow_blender(sources):
    with micn.Dataset().surface() as surface:
        source = surface.import_grid(micn.Source(sources[0]))
        mesher = g.GridToMesh(grid=source.o.grid, threshold=.3, adaptivity=.2)
        channel = surface.add_channel("Cells", mesh=mesher.o.mesh)
        controls = channel.inputs
        assert not controls
        threshold = channel.expose_input("Threshold", mesher.i.threshold, min_value=0., max_value=1.)
        assert isinstance(threshold, micn.ChannelInput)
        assert threshold.value == pytest.approx(.3)
        threshold.value = .6
        again = channel.expose_input("Threshold", mesher.i.threshold)
        assert again.identifier == threshold.identifier and again.value == pytest.approx(.6)
        adaptivity = channel.expose_input("Detail", mesher.i.adaptivity)
        include = channel.expose_input("Include", source.i.include)
    assert list(controls) == ["Include", "Threshold", "Detail"]
    assert include.value and adaptivity.value == pytest.approx(.2)
    assert mesher.node.inputs["Threshold"].links[0].from_socket.identifier == threshold.identifier
    assert _panels(surface) == ["Cells"]
    adaptivity.socket.name = "Adaptivity"
    assert list(controls) == ["Include", "Threshold", "Adaptivity"]
    getattr(surface.gn_mod.properties.inputs, threshold.identifier).value = .7
    assert threshold.value == pytest.approx(.7)
    surface.node_tree.interface.remove(adaptivity.socket)
    assert "Adaptivity" not in controls
    with pytest.raises(ReferenceError):
        _ = adaptivity.value


def test_include_drives_ram_and_survives_reload(sources):
    model = micn.DatasetModel.from_file(sources[0])
    ds = micn.load(model)
    channel = next(iter(ds.volume.bundle.values()))
    assert not channel.inputs
    include = channel.expose_input("Use data", channel.import_node.inputs["Include"])
    assert include.value and channel.included
    include.value = False
    include.keyframe_insert(frame=0)
    include.value = True
    include.keyframe_insert(frame=1)
    with pytest.raises(ValueError, match="animated"):
        channel.remove_input("Use data")
    stream = streams.stream_for_holder(ds.holder.object)
    bpy.context.scene.frame_set(0)
    ds.set_state(model, update_data=False)
    stream.sync_imports()
    assert not channel.included and not stream.channels[0].enabled
    bpy.context.scene.frame_set(1)
    stream.sync_imports()
    assert channel.included and stream.channels[0].enabled


def test_default_thresholds_keep_identifiers(sources, tmp_path):
    model = micn.DatasetModel(channels=[micn.Source(path, name=path.stem) for path in sources],
                              cache_option="PATH", cache_path=str(tmp_path))
    for recipe in model.channels:
        recipe.viz.surface = True
        recipe.viz.volume = False
    ds = micn.load(model)
    obj = ds.surface
    first, second = obj.bundle.values()
    assert _panels(obj) == ["DNA", "Signal"]
    a, b = [ch.inputs["Threshold"] for ch in (first, second)]
    assert a.identifier != b.identifier
    assert a.socket.min_value == 0 and a.socket.max_value == pytest.approx(1.001)
    for ch, control in ((first, a), (second, b)):
        assert ch.mesh.node.inputs["Threshold"].links[0].from_socket.identifier == control.identifier
    a.value = .44
    a.keyframe_insert(frame=1)
    b.value = .77
    model.channels[0].viz.name = "Nuclei"
    ds.set_state(model)
    assert _panels(obj) == ["Nuclei", "Signal"]
    assert a.value == pytest.approx(.44) and b.value == pytest.approx(.77)
    obj.node_tree.nodes["Channel Bundle"].bundle_items.move(1, 0)
    obj.sort_channel_inputs()
    assert _panels(obj) == ["Signal", "Nuclei"]
    assert list(obj.bundle) == _panels(obj)
    holder_name = ds.holder.object.name
    identifier = a.identifier
    path = str(tmp_path / "controls.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    attached = micn.Dataset.from_holder(bpy.data.objects[holder_name])
    restored = attached.surface.bundle["Nuclei"].inputs["Threshold"]
    assert restored.identifier == identifier and restored.value == pytest.approx(.44)
    assert attached.surface.bundle["Signal"].inputs["Threshold"].value == pytest.approx(.77)


def test_refuse_to_replace_other_links_or_animation(sources):
    ds = micn.Dataset()
    with ds.surface() as surface:
        src = surface.import_grid(micn.Source(sources[0]))
        mesh = g.GridToMesh(grid=src.o.grid)
        channel = surface.add_channel("Cells", mesh=mesh.o.mesh)
        with pytest.raises(ValueError, match="input"):
            channel.expose_input("Mesh", mesh.o.mesh)
        with pytest.raises(TypeError):
            channel.expose_input("Grid", mesh.i.grid)
        mesh.i.threshold.socket.keyframe_insert("default_value", frame=1)
        with pytest.raises(ValueError, match="animated"):
            channel.expose_input("Keyed", mesh.i.threshold)
        assert not channel.inputs and channel.input_panel is None
        channel.expose_input("Detail", mesh.i.adaptivity)
        with pytest.raises(ValueError, match="already exists"):
            channel.expose_input("Detail", src.i.include)
        with pytest.raises(ValueError, match="linked"):
            channel.expose_input("Other", mesh.i.adaptivity)
    with ds.volume() as volume:
        other = volume.import_grid(micn.Source(sources[1]))
        with pytest.raises(ValueError, match="input"):
            channel.expose_input("Include", other.i.include)
    assert list(channel.inputs) == ["Detail"]
    channel.inputs["Detail"].value = .42
    channel.remove_input("Detail")
    assert not channel.inputs and channel.input_panel is None
    assert not mesh.i.adaptivity.socket.is_linked
    assert mesh.i.adaptivity.socket.default_value == pytest.approx(.42)


def test_derived_mesh_inputs_follow_bundle_order(sources):
    with micn.Dataset().labelmask() as meshes:
        a, b = g.Cube(size=(1., 2., 3.)), g.Cube(vertices_x=4)
        first = meshes.add_channel("First", mesh=a.o.mesh)
        second = meshes.add_channel("Second", mesh=b.o.mesh)
        count = second.expose_input("X count", b.i.vertices_x, min_value=2, max_value=20)
        interface = meshes.node_tree.interface
        other = interface.new_panel("User panel")
        size = first.expose_input("Size", a.i.size)
    assert _panels(meshes) == ["First", "User panel", "Second"]
    assert other.name == "User panel"
    assert count.value == 4 and size.value[:] == pytest.approx((1., 2., 3.))
    size.value = (4., 5., 6.)
    first.remove_input("Size")
    assert a.i.size.socket.default_value[:] == pytest.approx((4., 5., 6.))
    assert _panels(meshes) == ["User panel", "Second"]
    count.modifier_input.driver_add("value").driver.expression = "8"
    with pytest.raises(ValueError, match="driven"):
        second.remove_input("X count")
    assert second.inputs["X count"].identifier == count.identifier


def test_legacy_threshold_is_read_in_place(sources):
    from microscopynodes.handle_blender_structs.node_handling import new_socket, group_input_output_for_socket

    ds = micn.Dataset()
    source = ds.add_channel(micn.Source(sources[0], name="DNA"), viz=micn.ChannelVizModel(surface=True))
    channel = ds.surface.bundle["DNA"]
    channel.remove_input("Threshold")
    tree = ds.surface.node_tree
    socket = new_socket(tree, source, "NodeSocketFloat", "THRESHOLD")
    tree.links.new(group_input_output_for_socket(tree.nodes["Group Input"], socket),
                   channel.mesh.node.inputs["Threshold"])
    channel.inputs["Threshold"].value = .55
    attached = micn.Dataset.from_holder(ds.holder.object).surface.bundle["DNA"]
    assert attached.input_panel is None
    assert attached.inputs["Threshold"].identifier == socket.identifier
    assert attached.inputs["Threshold"].value == pytest.approx(.55)
