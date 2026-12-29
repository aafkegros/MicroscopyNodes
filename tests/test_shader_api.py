"""Public shader controls and GUI reloads against real Blender node trees."""
import bpy
import numpy as np
import pytest
from cmap import Colormap
from nodebpy import TreeBuilder, geometry as g, shader as s
from nodebpy.builder import ShaderSocket

import microscopynodes as micn
from microscopynodes.nodes import shader as ms
from .test_dataset_state import sources


def pair():
    return micn.add_image(np.arange(1024, dtype='f4').reshape(2, 8, 8, 8),
                          channel_axis=0, channel_names=["A", "B"])


def test_dataset_and_shader_colormap_inputs(sources):
    data = np.arange(1024, dtype="f4").reshape(2, 8, 8, 8)
    model = micn.DatasetModel.from_array(data, axes_order="czyx", colormap=["red", "blue"])
    a, b = model.channels
    assert isinstance(a.viz.cmap, Colormap) and a.viz.cmap == Colormap("red")
    assert b.viz.cmap == Colormap("blue")
    gradient = Colormap(["red", "blue"])
    ds = micn.Dataset(data, axes_order="czyx", colormap=gradient, surface=True)
    for channel in ds.volume.channels.values():
        np.testing.assert_allclose(channel.shader.colormap.lut(2), gradient.lut(2), atol=1e-6)

    volume, other = ds.volume.channels.values()
    volume.shader.colormap = [(0., "black"), (.25, "white"), (1., "red")]
    assert isinstance(volume.shader.colormap, Colormap)
    stops = volume.shader.color_lut.color_ramp.elements
    assert [stop.position for stop in stops] == pytest.approx([0., .25, 1.])
    np.testing.assert_allclose(stops[1].color[:], (1., 1., 1., 1.))
    np.testing.assert_allclose(other.shader.colormap.lut(2), gradient.lut(2), atol=1e-6)
    volume.shader.colormap = {0.1: "blue", 0.8: "red"}
    assert [stop.position for stop in stops] == pytest.approx([.1, .8])
    volume.shader.apply(micn.VolumeShader(colormap=["blue", "white"]))
    mesh = next(iter(ds.surface.channels.values()))
    mesh.shader.apply(micn.MeshShader(colormap={0.: "blue", 1.: "white"}))
    assert isinstance(mesh.shader.colormap, Colormap)
    expected = Colormap(["blue", "white"]).lut(2)
    for shader in (mesh.shader, volume.shader):
        np.testing.assert_allclose(shader.colormap.lut(2), expected, atol=1e-6)


def test_live_style_copy_and_growth(sources):
    ds = pair()
    a, b = ds.volume.channels.values()
    branch = a.shader
    assert isinstance(branch, micn.VolumeBranch)
    b.shader.apply(branch.copy())
    branch.colormap = "inferno"
    branch.color_lut.color_ramp.elements[1].position = .017
    branch.contrast_limits = [(0., 0.), (.2, .4), (.7, .8), (1., 1.)]
    branch.alpha_limits = (.1, .9)
    branch.alpha_mode = "Constant Alpha"
    branch.opacity = .7
    branch.emission = False
    style = branch.copy()
    b.shader.apply(style)
    assert b.shader.material == branch.material
    assert b.shader.contrast_limits == branch.contrast_limits
    assert b.shader.alpha_limits == pytest.approx((.1, .9))
    assert b.shader.alpha_mode == "Constant Alpha"
    assert not b.shader.emission and b.shader.opacity == pytest.approx(.7)
    assert b.shader.color_lut.color_ramp.elements[1].position == pytest.approx(.017)
    branch.contrast_limits = (.25, .75)
    branch.colormap = "viridis"
    assert b.shader.contrast_limits == style.contrast_limits
    assert b.shader.color_lut.color_ramp.elements[1].position == pytest.approx(.017)
    tree = branch.node_tree
    add = tree.nodes["Add Shaders"]
    assert len(add.inputs) == 2
    add.node_tree = micn.nodes.shader.AddShaders.create_group(3)
    count = len(add.inputs)
    src = add.inputs[0].links[0].from_socket
    tree.links.remove(add.inputs[0].links[0])
    tree.links.new(src, add.inputs[-1])
    a.visible = False
    assert branch.slot == count - 1
    with ds.volume() as volume:
        for i in range(count - 1):
            volume.add_channel(f"Copy {i}", grid=a.grid, shader=style)
    assert len(ds.volume.object.data.materials) == 1
    assert branch.slot == count - 1 and not a.visible
    assert len({c.shader.slot for c in ds.volume.channels.values()}) == count + 1


def test_scoped_volume_edits(sources):
    ds = pair()
    a, b = ds.volume.channels.values()
    tree = a.shader.node_tree
    original = b.shader.microscopy_shading
    count = len(tree.nodes)
    with pytest.raises(TypeError):
        with a.shader.edit() as edit:
            edit.contrast_input = edit.intensity ** 2
            edit.alpha = edit.color
    assert len(tree.nodes) == count
    assert a.shader.contrast.inputs["Fac"].links[0].from_node == a.shader.attribute
    a.visible = False
    with a.shader.edit() as edit:
        edit.contrast_input = edit.intensity ** 2
        edit.alpha = edit.intensity
        edit.output = s.VolumeAbsorption(color=edit.color, density=edit.alpha).o.volume
    assert not a.visible
    assert a.shader.microscopy_shading.inputs["Alpha"].links[0].from_node == a.shader.attribute
    with a.shader.edit() as edit:
        assert edit.output.socket.node.type == 'VOLUME_ABSORPTION'
        assert edit.contrast_input.socket.node.parent == a.shader.frame
    assert b.shader.microscopy_shading == original


def test_mesh_filter_and_copy(sources):
    with micn.Dataset().surface() as surface:
        a = surface.add_channel("A", mesh=g.Cube().o.mesh,
                                shader=micn.MeshShader(attribute="mean", colormap="magma"))
        b = surface.add_channel("B", mesh=a.mesh, shader=a.shader.copy())
    shader = a.shader
    assert isinstance(shader, micn.MeshBranch)
    assert b.shader.signal_attribute.attribute_name == "mean"
    assert b.shader.signal_attribute != shader.signal_attribute
    with shader.edit() as edit:
        edit.output = s.Emission(color=edit.color).o.emission
    assert shader.filter.inputs["Shader"].links[0].from_node.type == 'EMISSION'
    assert shader.filter.inputs["Attribute"].links[0].from_node == shader.attribute
    assert shader.attribute.attribute_name == "A"
    assert shader.signal_attribute.attribute_name == "mean"
    assert b.shader.filter.inputs["Shader"].links[0].from_node == b.shader.principled


@pytest.mark.parametrize("data,settings", [(True, False), (False, True), (True, True)])
def test_panel_round_trip(sources, tmp_path, data, settings):
    scene = bpy.context.scene
    scene.MiN_input_file = str(sources[0])
    scene.MiN_cache_option = "PATH"
    scene.MiN_cache_path = str(tmp_path)
    row = scene.MiN_channelList[0]
    row.name = "DNA"
    row.volume = True
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    ds = micn.Dataset.from_holder(scene.MiN_reload)
    channel = ds.volume.channels["DNA"]
    shader = channel.shader
    original = shader.emission
    shader.emission = not original
    shader.opacity = .3
    multiplier = shader.volume_alpha.inputs["Alpha Multiplier"]
    multiplier.keyframe_insert("default_value", frame=1)
    shader.opacity = .8
    multiplier.keyframe_insert("default_value", frame=2)
    with shader.edit() as edit:
        edit.contrast_input = edit.intensity ** 2
        edit.output = s.VolumeAbsorption(color=edit.color, density=edit.alpha).o.volume
    row.name = "Renamed"
    scene.MiN_update_data = data
    scene.MiN_update_settings = settings
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    name = "Renamed" if settings else "DNA"
    assert channel.name == shader.attribute.attribute_name == name
    assert shader.emission == (original if settings else not original)
    assert shader.contrast.inputs["Fac"].links[0].from_node.type == 'MATH'
    assert len(ds.volume.object.data.materials) == 1
    if data and settings:
        path = str(tmp_path / "edited.blend")
        holder = ds.holder.object.name
        bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False)
        bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
        ds = micn.Dataset.from_holder(bpy.data.objects[holder])
        shader = ds.volume.channels[name].shader
    with shader.edit() as edit:
        assert edit.output.socket.node.type == 'VOLUME_ABSORPTION'
    for frame, opacity in [(1, .3), (2, .8)]:
        bpy.context.scene.frame_set(frame)
        assert shader.opacity == pytest.approx(opacity)


def test_gui_empty_channel(sources):
    ds = pair()
    bpy.context.view_layer.objects.active = ds.volume.object
    assert bpy.ops.microscopynodes.add_empty_channel() == {"FINISHED"}
    empty = ds.volume.channels["Channel 2"]
    assert empty.import_node is None and empty.shader.material == ds.volume.material
    assert empty.shader.attribute.attribute_name == empty.name
    target = ds.volume.node_tree.nodes["Channel Bundle"].inputs[empty.name]
    assert not target.is_linked
    assert empty.shader.frame["_MiN_bundle_socket"] == target.identifier
    key, frame = empty.identifier, empty.shader.frame
    with ds.volume() as volume:
        volume.replace_channel(empty.name, grid=volume.channels["A"].grid)
    assert empty.grid.socket == ds.volume.channels["A"].grid.socket
    assert empty.identifier == key and empty.shader.frame == frame


@pytest.mark.parametrize("storage", ["IN_RAM", "PATH"])
def test_display_samples(example, tmp_path, storage):
    intensity = example("intensity", main=False)
    colors = example("rgb", main=False)
    diverging, unit_display_range = intensity["diverging"], intensity["unit_display_range"]
    linear_rgb, shade_rgb = colors["linear_rgb"], colors["shade_rgb"]

    signed, _, stops = diverging(np.array([-2, 0, 1, 6]), color_range=(-1, 3))
    rgb = linear_rgb(np.array([[[0, 0, 0], [255, 64, 0], [64, 32, 0], [0, 0, 0]]]),
                     white=255, srgb=False)
    values = np.vstack([signed, rgb[:, 0]])
    data = np.tile(values[:, None, None, :], (1, 4, 4, 1))
    model = micn.DatasetModel.from_image(data, channel_axis=0, channel_names=["Signed", "R", "G", "B"])
    model.cache_option = storage
    model.cache_path = str(tmp_path)
    ds = micn.Dataset(model)
    signed_channel, red, green, blue = ds.volume.channels.values()
    signed_channel.shader.contrast_limits = stops
    unit_display_range(signed_channel)
    shade_rgb(red, green, blue)
    assert red.visible and not green.visible and not blue.visible
    assert green.included and blue.included
    assert red.shader.microscopy_shading.inputs["Color"].links[0].from_node.type == 'MIX'

    for (name, sampled), row in zip(_sample_grids(ds, 4), values, strict=True):
        np.testing.assert_allclose(sampled, row * .9999, atol=1e-5, err_msg=name)


@pytest.mark.parametrize("storage", ["IN_RAM", "PATH"])
def test_original_grid_samples(sources, tmp_path, storage):
    rows = {
        "Signed": np.array([-12., -0.5, 0., 3.25], dtype="f4"),
        "Offset": np.array([100, 110, 150, 200], dtype="uint16"),
        "Constant": np.full(4, -7., dtype="f4"),
    }
    ds = micn.Dataset(cache_option=storage, cache_path=tmp_path)
    with ds.volume() as volume:
        for name, row in rows.items():
            raw = volume.import_grid(np.tile(row, (4, 4, 1)), name=name, normalized=False)
            volume.add_channel(name, grid=raw.o.grid)
    for name, sampled in _sample_grids(ds, 4):
        np.testing.assert_allclose(sampled, rows[name], rtol=1e-6, err_msg=name)


def _sample_grids(ds, count):
    with TreeBuilder.geometry(ds.volume.node_tree, arrange=None, split_inputs=False) as builder:
        points = g.Points(count=count).o.points
        for name, channel in ds.volume.channels.items():
            sample = g.SampleGridIndex.float(grid=channel.grid, x=g.Index().o.index, y=1, z=1)
            points = g.StoreNamedAttribute.point.float(
                geometry=points, name=name, value=sample.o.value,
            ).o.geometry
        builder.link(points, ds.volume.node_tree.nodes["Group Output"].inputs["Geometry"])
    bpy.context.view_layer.update()
    obj = ds.volume.object.evaluated_get(bpy.context.evaluated_depsgraph_get())
    geometry = obj.evaluated_geometry()
    cloud = geometry.pointcloud
    for name in ds.volume.channels:
        sampled = np.empty(count, dtype='f4')
        cloud.attributes[name].data.foreach_get("value", sampled)
        yield name, sampled


def test_em_preset(sources, example):
    open_em = example("em", main=False)["open_em"]
    ds = open_em(str(sources[0]), density=.5)
    shader = next(iter(ds.volume.channels.values())).shader
    assert shader.alpha_mode == "Constant Alpha"
    assert shader.opacity == pytest.approx(.05) and not shader.emission
    assert shader.alpha_limits == shader.contrast_limits == (0., 1.)
    stops = shader.color_lut.color_ramp.elements
    np.testing.assert_allclose(stops[0].color[:3], (0., 0., 0.))
    np.testing.assert_allclose(stops[-1].color[:3], (1., 1., 1.))


def test_explicit_viz_shaders(sources):
    viz = micn.ChannelVizModel(cmap="magma", opacity=.35, emission=False,
                               contrast_limits=[(0., 0.), (.25, .6), (1., 1.)])
    volume_style = viz.volume_shader
    assert isinstance(volume_style, micn.VolumeShader)
    assert volume_style.colormap == viz.cmap and volume_style.alpha_mode is None
    volume_style.contrast_limits[1] = (.5, .8)
    assert viz.volume_shader.contrast_limits[1] == (.25, .6)
    mesh_style = viz.mesh_shader
    assert isinstance(mesh_style, micn.MeshShader)
    assert mesh_style.colormap == viz.cmap and mesh_style.attribute is None
    mesh_style.attribute = "mean"
    assert viz.mesh_shader.attribute is None

    ds = micn.Dataset()
    with ds.volume() as volume:
        first = volume.import_grid(sources[0], name="DNA")
        second = volume.import_grid(sources[1], name="Signal")
        output = volume.add_channel("Custom", grid=first.o.grid, shader=volume_style)
    assert output.import_node.node == ds.volume.sources["DNA"].node
    assert output.shader.opacity == pytest.approx(.35) and not output.shader.emission
    np.testing.assert_allclose(output.shader.contrast_limits, volume_style.contrast_limits)
    with ds.volume() as volume:
        volume.replace_channel("Custom", grid=second.o.grid)
    assert output.import_node.node == ds.volume.sources["Signal"].node
    assert output.shader.opacity == pytest.approx(.35)
    for rep in (ds.surface, ds.labelmask):
        with rep() as obj:
            mesh = obj.add_channel("Mesh", mesh=g.Cube().o.mesh, shader=viz.mesh_shader)
        assert mesh.shader.principled.inputs["Emission Strength"].default_value == 0
        assert mesh.shader.copy().emission is False
        mesh.shader.principled.inputs["Emission Strength"].default_value = 2.
        assert mesh.shader.emission
        assert mesh.shader.copy().emission is None
        assert mesh.import_node is None


def test_standalone_shader_paths(sources):
    material = bpy.data.materials.new("Standalone shaders")
    material.use_nodes = True
    tree = material.node_tree
    stops = [(0., 0.), (.4, .75), (1., 1.)]
    with TreeBuilder.shader(tree, clear=True, arrange=None):
        intensity = s.Attribute(attribute_name="density").o.factor
        volume = ms.volume_shader(
            intensity, colormap="coolwarm", contrast_limits=stops, alpha_limits=(.2, .8),
            emission=False, opacity=.35, alpha_mode="Constant Alpha",
        )
        mesh = ms.mesh_shader(intensity, colormap="magma", emission=False)
        assert isinstance(volume, ms.VolumeShaderNodes) and isinstance(mesh, ms.MeshShaderNodes)
        for path in (volume, mesh):
            assert isinstance(path.shader, ShaderSocket) and not path.shader.socket.is_linked
        display = ms.draw_histogram(np.array([1, 2, 0]))
        output = s.MaterialOutput(surface=mesh.shader, volume=volume.shader)
    assert output.node.inputs["Volume"].links[0].from_node == volume.shading.node
    assert output.node.inputs["Surface"].links[0].from_node == mesh.principled.node
    assert volume.contrast.i.factor.socket.links[0].from_socket == intensity.socket
    assert volume.alpha_ramp.i.factor.socket.links[0].from_socket == intensity.socket
    assert mesh.color_lut.i.factor.socket.links[0].from_socket == intensity.socket
    assert mesh.principled.i.emission_strength.socket.default_value == 0.
    assert volume.shading.i.emission_scattering.socket.default_value == 1.
    assert volume.volume_alpha.i.alpha_multiplier.socket.default_value == pytest.approx(3.5)
    assert volume.volume_alpha.i.alpha_mode.socket.default_value == "Constant Alpha"
    np.testing.assert_allclose([(e.position, e.color[3]) for e in volume.contrast.node.color_ramp.elements], stops)
    np.testing.assert_allclose([e.position for e in volume.alpha_ramp.node.color_ramp.elements], [.2, .8])
    assert len(volume.color_lut.node.color_ramp.elements) > 2
    assert not any(n.type == "FRAME" or n.name == "Add Shaders" for n in tree.nodes)
    ms.set_histogram(display, [0, 1])
    assert display.id_data == tree and len(display.mapping.curves[0].points) == 4


def test_shader_paths_in_channel_edits(sources):
    ds = pair()
    a, b = ds.volume.channels.values()
    other = b.shader.microscopy_shading
    frame, slot = a.shader.frame, a.shader.slot
    a.visible = False
    with a.shader.edit() as edit:
        replacement = ms.volume_shader(edit.intensity, colormap="coolwarm", opacity=.2)
        edit.output = replacement.shader
    assert a.shader.frame == frame and a.shader.slot == slot and not a.visible
    assert replacement.shading.node.parent == frame
    with a.shader.edit() as edit:
        assert edit.output.socket == replacement.shader.socket
    assert b.shader.microscopy_shading == other

    with ds.surface() as surface:
        channel = surface.add_channel("Cells", mesh=g.Cube().o.mesh)
    mask = channel.shader.filter
    with channel.shader.edit() as edit:
        mesh = ms.mesh_shader(s.Attribute(attribute_name="signal").o.factor, colormap="viridis")
        edit.output = mesh.shader
    assert channel.shader.filter == mask
    assert mask.inputs["Shader"].links[0].from_node == mesh.principled.node
    assert mask.inputs["Attribute"].links[0].from_node == channel.shader.attribute


def test_invalid_volume_controls_preserve_graph(sources):
    branch = pair().volume.channels["A"].shader
    nodes = set(branch.node_tree.nodes)
    for kwargs in ({"opacity": -1}, {"contrast_limits": (.9, .1)}, {"alpha_mode": "unknown"}):
        with pytest.raises(ValueError):
            with branch.edit() as edit:
                edit.output = ms.volume_shader(edit.intensity, **kwargs).shader
        assert set(branch.node_tree.nodes) == nodes


def test_shader_paths_example(example):
    result = example("shader_paths")
    with result["channel"].shader.edit() as edit:
        assert edit.output.socket == result["volume"].shader.socket
    material = result["sphere"].active_material
    assert result["surface"].shader.node.id_data == material.node_tree
    assert len(result["histogram"].mapping.curves[0].points) == 32


def test_channel_shader_menu(sources):
    from types import SimpleNamespace
    from microscopynodes.ui.node_menus import shader

    ds = pair()
    obj = ds.volume
    bpy.context.view_layer.objects.active = obj.object
    tree = obj.material.node_tree
    bundle = obj.node_tree.nodes["Channel Bundle"]
    bundle.bundle_items.new("FLOAT", "Signal")
    bundle.bundle_items.new("GEOMETRY", "Outline")
    original = obj.channels["A"].shader
    original.opacity = .37
    frame = original.frame
    geometry_nodes = set(obj.node_tree.nodes)
    rows = {}

    def row():
        item = SimpleNamespace()
        def operator(identifier, *, text, icon, **kwargs):
            assert identifier == "microscopynodes.add_channel_shader"
            item.icon = icon
            rows[text] = item
            return item
        item.operator = operator
        return item

    menu = SimpleNamespace(layout=SimpleNamespace(row=row))
    context = SimpleNamespace(object=obj.object, space_data=SimpleNamespace(edit_tree=tree))
    shader.MIN_MT_CHANNEL_SHADER_ADD.draw(menu, context)
    assert list(rows) == ["A", "B", "Signal", "Outline"]
    assert not rows["A"].enabled and not rows["B"].enabled
    assert rows["Signal"].enabled and rows["Signal"].icon == "VOLUME_DATA"
    assert rows["Outline"].enabled and rows["Outline"].icon == "MESH_DATA"

    def add(item):
        return bpy.ops.microscopynodes.add_channel_shader(socket_id=item.socket_id, object_uid=item.object_uid)

    assert add(rows["A"]) == {"CANCELLED"}
    for name in ("Signal", "Outline"):
        assert add(rows[name]) == {"FINISHED"}
        assert obj.channels[name].shader.attribute.attribute_name == name
        assert add(rows[name]) == {"CANCELLED"}
    assert obj.channels["Signal"].shader_slot == 2
    assert obj.channels["Outline"].shader_slot == 0
    assert original.frame == frame and original.opacity == pytest.approx(.37)
    assert list(obj.channels) == list(rows) and set(obj.node_tree.nodes) == geometry_nodes
    rows.clear()
    shader.MIN_MT_CHANNEL_SHADER_ADD.draw(menu, context)
    assert all(not item.enabled for item in rows.values())
    context.space_data.edit_tree = bpy.data.node_groups.new("Other", "ShaderNodeTree")
    assert shader.channel_target(context) is None


def test_channel_shader_rechecks_target_and_preserves_custom_output(sources):
    ds = pair()
    with ds.multichannel("Other") as other:
        pass
    for obj in (ds.volume, other):
        obj.node_tree.nodes["Channel Bundle"].bundle_items.new("GEOMETRY", "Outline")
    target = ds.volume.node_tree.nodes["Channel Bundle"].inputs["Outline"]
    args = dict(object_uid=ds.volume.object.session_uid, socket_id=target.identifier)
    bpy.context.view_layer.objects.active = other.object
    assert bpy.ops.microscopynodes.add_channel_shader(**args) == {"CANCELLED"}
    assert other.channels["Outline"].shader_slot is None

    bpy.context.view_layer.objects.active = ds.volume.object
    tree = ds.volume.material.node_tree
    surface = tree.get_output_node("ALL").inputs["Surface"]
    custom = tree.nodes.new("ShaderNodeBsdfDiffuse")
    tree.links.new(custom.outputs[0], surface)
    nodes = set(tree.nodes)
    assert bpy.ops.microscopynodes.add_channel_shader(**args) == {"CANCELLED"}
    assert surface.links[0].from_node == custom and set(tree.nodes) == nodes
