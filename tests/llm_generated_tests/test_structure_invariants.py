from pathlib import Path

import bpy
import numpy as np

import microscopynodes
from microscopynodes.blender_state import Dataset
from microscopynodes.blender_state.import_pipeline import build_request, run_import
from microscopynodes.ui.gui_to_data_model import parse_blender_ui

from ..utils import prep_load, do_load


def _dataset_from_reload():
    return Dataset.from_holder(bpy.context.scene.MiN_reload)


def _set_slice_cube_to_normalized_bounds(dataset_model, dataset, bounds_min, bounds_max):
    _, _, extent = dataset_model.intermediate_bbox
    bounds_min = np.array(bounds_min, dtype=float)
    bounds_max = np.array(bounds_max, dtype=float)
    center = (bounds_min + bounds_max) / 2.0
    size = bounds_max - bounds_min

    dataset.slicecube.object.location = dataset_model.dataset_origin_world + center * extent
    dataset.slicecube.object.scale = np.maximum(size * extent / 2.0, 1e-5)
    bpy.context.view_layer.update()


def _rounded_point_set(points):
    return {
        tuple(np.round(point, 6))
        for point in np.asarray(points, dtype=float)
    }


def _evaluate_object_for_test(obj):
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    obj.evaluated_get(depsgraph)
    depsgraph.update()


def _load_single_surface_with_affine_translation(translation):
    prep_load("5D_5cube")
    for ch in bpy.context.scene.MiN_channelList:
        ch.volume = False
        ch.surface = (ch.ix == 0)
        ch.labelmask = False

    dataset_model = parse_blender_ui()
    affine = np.array(dataset_model.channels[0].data.affine, dtype=float)
    affine[:3, 3] = np.array(translation, dtype=float)
    dataset_model.channels[0].data.affine = affine.tolist()

    scene = bpy.context.scene
    dataset = run_import(build_request(
        dataset_model, holder=scene.MiN_reload,
        update_data=scene.MiN_update_data, update_settings=scene.MiN_update_settings,
        overwrite_background_color=scene.MiN_overwrite_background_color,
        overwrite_render_settings=scene.MiN_overwrite_render_settings,
    ))
    dataset.slicecube.object.scale = tuple(
        float(value) * 100.0
        for value in dataset.slicecube.object.scale
    )

    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_obj = dataset.surface.object.evaluated_get(depsgraph)
    mesh = eval_obj.to_mesh()
    try:
        coords = np.array([v.co[:] for v in mesh.vertices], dtype=float)
    finally:
        eval_obj.to_mesh_clear()

    return coords.min(axis=0), coords.max(axis=0)


def test_volume_load_builds_expected_geometry_and_shader_structure():
    prep_load("5D_5cube")
    for ch in bpy.context.scene.MiN_channelList:
        ch.volume = True
        ch.surface = False
        ch.labelmask = False

    dataset_model = do_load()
    dataset = _dataset_from_reload()

    assert dataset.holder is not None
    assert dataset.axes is not None
    assert dataset.slicecube is not None
    assert dataset.volume is not None

    gn_nodes = dataset.volume.node_group.nodes
    assert gn_nodes.get("Group Input") is not None
    assert gn_nodes.get("Join") is not None
    assert gn_nodes.get("Set Material") is not None
    assert gn_nodes.get("Group Output") is not None

    mat = dataset.volume.object.data.materials[0]
    assert mat.name == f"{dataset_model.name} volume"
    shader_nodes = mat.node_tree.nodes
    assert shader_nodes.get("Add Shaders") is not None
    assert shader_nodes.get("Material Output") is not None

    visible_channels = [ch for ch in dataset_model.channels if ch.viz.volume]
    for ch in visible_channels:
        key = dataset.volume.channels[ch.name].import_node.node["_MiN_source_id"]
        assert gn_nodes.get(f"IMPORT_{key}") is not None
        slicer = gn_nodes.get(f"SLICE_CUBE_{key}")
        if dataset_model.slice_cube_mode == "GEOMETRY":
            assert slicer is not None
        else:
            assert slicer is None
        channel = dataset.volume.channels[ch.name]
        assert channel.shader.frame["_MiN_bundle_socket"] == channel._input.identifier
        assert channel.shader.microscopy_shading.parent == channel.shader.frame


def test_surface_reload_does_not_reconnect_removed_shader_link():
    prep_load("5D_5cube")
    for ch in bpy.context.scene.MiN_channelList:
        ch.volume = False
        ch.surface = True
        ch.labelmask = False

    dataset_model = do_load()
    dataset = _dataset_from_reload()
    surface = dataset.surface
    mat = surface.object.data.materials[0]

    material_output = mat.node_tree.nodes["Material Output"]
    output_input = material_output.inputs["Surface"]
    assert len(output_input.links) == 1
    mat.node_tree.links.remove(output_input.links[0])
    assert len(output_input.links) == 0

    reloaded = Dataset.from_holder(bpy.context.scene.MiN_reload)
    reloaded.update(
        dataset_model,
        update_data=bpy.context.scene.MiN_update_data,
        update_settings=bpy.context.scene.MiN_update_settings,
    )

    assert len(material_output.inputs["Surface"].links) == 0


def test_visibility_socket_matches_channel_visibility():
    prep_load("5D_5cube")
    for ch in bpy.context.scene.MiN_channelList:
        ch.volume = (ch.ix % 2 == 0)
        ch.surface = False
        ch.labelmask = False

    dataset_model = do_load()
    dataset = _dataset_from_reload()

    for ch in dataset_model.channels:
        if not ch.viz.volume:
            continue
        assert dataset.volume.channels[ch.name].import_node.node.inputs["Include"].default_value


def test_volume_infer_visibility_returns_boolean_mask():
    prep_load("5D_5cube")
    for ch in bpy.context.scene.MiN_channelList:
        ch.volume = True
        ch.surface = False
        ch.labelmask = False

    do_load()
    dataset = _dataset_from_reload()
    from microscopynodes.ui.gui_to_data_model import infer_visibility
    mask = infer_visibility(dataset.volume)

    assert mask.dtype == bool
    assert mask.ndim == 3
    assert np.any(mask)
    assert dataset.volume.node_group.nodes.get("[visibility] Active Grid Positions") is None


def test_parse_clears_reload_when_holder_no_longer_passes_poll():
    prep_load("5D_5cube")
    for ch in bpy.context.scene.MiN_channelList:
        ch.volume = True
        ch.surface = False
        ch.labelmask = False

    do_load()
    holder = bpy.context.scene.MiN_reload
    assert holder is not None

    for child in list(holder.children):
        bpy.data.objects.remove(child, do_unlink=True)

    bpy.context.scene.MiN_update_data = False
    bpy.context.scene.MiN_update_settings = False

    parse_blender_ui()

    assert bpy.context.scene.MiN_reload is None
    assert bpy.context.scene.MiN_update_data is True
    assert bpy.context.scene.MiN_update_settings is True


def test_parse_clears_reload_when_holder_is_unlinked_from_scene():
    prep_load("5D_5cube")
    for ch in bpy.context.scene.MiN_channelList:
        ch.volume = True
        ch.surface = False
        ch.labelmask = False

    do_load()
    holder = bpy.context.scene.MiN_reload
    assert holder is not None

    for collection in list(holder.users_collection):
        collection.objects.unlink(holder)

    bpy.context.scene.MiN_update_data = False
    bpy.context.scene.MiN_update_settings = False

    parse_blender_ui()

    assert bpy.context.scene.MiN_reload is None
    assert bpy.context.scene.MiN_update_data is True
    assert bpy.context.scene.MiN_update_settings is True


def test_surface_affine_translation_offsets_local_mesh_vertices():
    base_mins, base_maxs = _load_single_surface_with_affine_translation((0.0, 0.0, 0.0))
    translated_mins, translated_maxs = _load_single_surface_with_affine_translation((7.0, 11.0, 13.0))

    np.testing.assert_allclose(translated_mins - base_mins, np.array([7.0, 11.0, 13.0]), atol=1e-4)
    np.testing.assert_allclose(translated_maxs - base_maxs, np.array([7.0, 11.0, 13.0]), atol=1e-4)
