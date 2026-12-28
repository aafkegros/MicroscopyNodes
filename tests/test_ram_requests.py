"""Per-instance demand before budgeting or writing packed data back to Blender."""
import bpy
import dask.array as da
import numpy as np
from mathutils import Matrix

import microscopynodes as micn
from microscopynodes.blender_state import import_pipeline
from microscopynodes.streaming import handlers, viewport
from microscopynodes.ui.preferences import addon_preferences
from .test_dataset_state import sources


def paired_model(size=8):
    data = da.ones((2, size, size, size), chunks=(1, 8, 8, 8), dtype="f4")
    model = micn.DatasetModel.from_array(data, axes_order="tzyx", channel_names=["DNA"])
    model.channels[0].viz.surface = True
    return model


def test_stage_recipes_then_resolve_instances(sources):
    job = import_pipeline.prepare_data(import_pipeline.build_request(paired_model()))
    try:
        stream = job.stream
        channel, = stream.channels
        assert {r.recipe for r in channel.requests} == {"surface", "volume"}
        assert all(r.node is None for r in channel.requests)
        assert not channel.nodes
        staged = channel.key
        ds = import_pipeline.apply_import(job)
        assert {r.node for r in channel.requests} == {
            ds.volume.sources["DNA"].node, ds.surface.sources["DNA"].node,
        }
        assert all(r.recipe is None and r.frame == staged[0] for r in channel.requests)
        assert channel.key == staged
    finally:
        job.close()


def test_staged_editor_uses_exact_node_and_prospective_affine(sources, monkeypatch):
    staged = []
    apply = import_pipeline.apply_import

    def inspect(job, **kwargs):
        channel, = job.stream.channels
        assert not channel.nodes
        staged.extend(channel.requests)
        return apply(job, **kwargs)

    monkeypatch.setattr(import_pipeline, "apply_import", inspect)
    with micn.Dataset(dynamic_scale=True).volume() as volume:
        raw = volume.import_grid(np.ones((4, 4, 4)), scale=(3, 2, 1))
        assert raw.node.inputs["Scale Mode"].default_value == "Multiscale"
        raw.node.inputs["Scale Mode"].default_value = "Static Scale"
        volume.add_channel("A", grid=raw.o.grid)
        volume.add_channel("B", grid=raw.o.grid)
        copy = volume.node_tree.nodes.new("GeometryNodeGroup")
        copy.node_tree = raw.node.node_tree
        copy["_MiN_source_id"] = raw.node["_MiN_source_id"]
        copy["_MiN_unloaded"] = True
        copy.inputs["Holder"].default_value = volume.dataset.holder.object
        copy.inputs["Include"].default_value = True
    request, = staged
    assert request.node == raw.node and request.recipe is None
    assert request.mode == raw.node.inputs["Scale Mode"].default_value == "Static Scale"
    np.testing.assert_array_equal(request.affine.diagonal(), [1, 2, 3, 1])
    channel, = handlers.stream_for_holder(volume.dataset.holder.object).channels
    assert [r.node for r in channel.requests] == [raw.node]
    assert copy.get("_MiN_unloaded")


def test_collect_is_read_only_and_delivery_adopts_copy(sources):
    ds = micn.add_image(np.ones((8, 8, 8)), name="Sample")
    stream = handlers.stream_for_holder(ds.holder.object)
    channel, = stream.channels
    original, = channel.nodes
    tree = original.id_data
    copy = tree.nodes.new("GeometryNodeGroup")
    copy.node_tree = original.node_tree
    copy["_MiN_source_id"] = original["_MiN_source_id"]
    copy["_MiN_binding_id"] = original["_MiN_binding_id"]
    for key in ("Include", "Holder", "Source"):
        copy.inputs[key].default_value = original.inputs[key].default_value
    copy.inputs["Scale Mode"].default_value = "Multiscale"
    original.inputs["Scale Mode"].default_value = "Static Scale"
    copy.inputs["Size X"].default_value = 1
    copy.name = "Unconnected copy"
    for _ in range(2):
        stream.prepare_view()
        assert {r.node: r.mode for c in stream.channels for r in c.requests} == {
            original: "Static Scale", copy: "Multiscale",
        }
        assert copy.inputs["Size X"].default_value == 1
    stream.refresh(interactive=False)
    assert copy.inputs["Size X"].default_value == 8
    tree.nodes.remove(original)
    stream.prepare_view()
    survivor, = stream.channels
    assert [r.node for r in survivor.requests] == [copy]


def test_evaluated_affines_and_visibility(sources, monkeypatch):
    scene = bpy.context.scene
    scene.frame_set(0)
    ds = micn.Dataset(paired_model())
    stream = handlers.stream_for_holder(ds.holder.object)
    channel, = stream.channels
    a = ds.volume.sources["DNA"].node
    b = ds.surface.sources["DNA"].node
    shift = b.inputs["Affine XT"]
    start = shift.default_value
    for frame, value in [(0, start), (1, start + 1000)]:
        shift.default_value = value
        shift.keyframe_insert("default_value", frame=frame)
    projection = Matrix.Scale(.1, 4) @ stream.holder.matrix_world.inverted()
    monkeypatch.setattr(viewport, "_viewport_projection", lambda window: projection)
    monkeypatch.setattr(addon_preferences(), "ram_view", "AUTO")
    monkeypatch.setattr(addon_preferences(), "ram_slice_cube", False)
    scene.frame_set(0)
    stream.prepare_view()
    assert channel.view is not None
    scene.frame_set(1)
    stream.prepare_view()
    requests = {r.node: r for c in stream.channels for r in c.requests}
    assert requests[a].frame == requests[b].frame == 1
    assert requests[a].visible and not requests[b].visible
    assert requests[b].affine[0, 3] == start + 1000
    assert requests[a].affine[0, 3] == start
    assert sum(c.visible for c in stream.channels) == 1
    ds.volume.object.hide_set(True)
    stream.prepare_view()
    channel, = stream.channels
    assert [r.node for r in channel.requests] == [b] and not channel.visible
    ds.surface.object.hide_render = True
    monkeypatch.setattr(viewport, "_camera_projection", lambda *_: projection)
    stream.prepare_view(bpy.context.evaluated_depsgraph_get())
    assert [r.node for r in channel.requests] == [a] and channel.visible


def test_custom_matrix_forces_full_view_with_budget(sources, monkeypatch):
    ds = micn.Dataset(paired_model(48))
    stream = handlers.stream_for_holder(ds.holder.object)
    channel, = stream.channels
    node = ds.surface.sources["DNA"].node
    tree = node.id_data
    custom = tree.nodes.new("FunctionNodeCombineMatrix")
    tree.links.new(custom.outputs[0], node.inputs["Channel Affine Matrix"])
    prefs = addon_preferences()
    monkeypatch.setattr(prefs, "ram_limit_mib", 1)
    monkeypatch.setattr(prefs, "ram_view", "AUTO")
    monkeypatch.setattr(viewport, "_viewport_projection", lambda window: Matrix.Translation((1e6, 0, 0)))
    stream.refresh(interactive=False)
    requests = {r.node: r for c in stream.channels for r in c.requests}
    assert requests[node].affine is None and requests[node].view is None
    assert not requests[ds.volume.sources["DNA"].node].visible
    channel = next(c for c in stream.channels if node in c.nodes)
    assert channel.visible and channel.view is None
    assert not channel.key and "RAM Limit" in channel.error
    assert node.inputs["Channel Affine Matrix"].links[0].from_node == custom
