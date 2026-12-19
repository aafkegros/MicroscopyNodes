import bpy
import dask.array as da
import numpy as np
import pytest
from cmap import Colormap

import microscopynodes
from databpy import named_attribute
from microscopynodes.blender_state import DatasetState, Scene
from microscopynodes.data_model import ChannelModel, DatasetModel
from microscopynodes.handle_blender_structs.node_handling import get_modifier_input_socket
from microscopynodes.ui.gui_to_data_model import parse_blender_ui

from ..utils import prep_load, do_load


def _set_import_scale(scale_name):
    bpy.context.scene.MiN_import_scale = scale_name


def _make_channel(name="Channel 0", affine=None):
    if affine is None:
        affine = np.eye(4).tolist()
    channel = ChannelModel(
        cache_path="/tmp/example",
        data={
            "dataset_resolution": 0,
            "ix": 0,
            "axes_order": "xyz",
            "affine": affine,
            "unit": 1e-6,
            "source": "test",
        },
        viz={
            "volume": True,
            "surface": False,
            "labelmask": False,
            "emission": True,
            "cmap": Colormap([(1.0, 1.0, 1.0, 1.0)]),
            "surf_resolution": 0,
            "name": name,
        },
    )
    channel.data._source_array_cache = da.zeros((4, 6, 8), dtype=np.uint16)
    return channel


def test_parse_physical_scale_mode_uses_physical_pixel_sizes():
    prep_load("5D_5cube")
    bpy.context.scene.MiN_unit = "MICROMETER"
    bpy.context.scene.MiN_x_size = 0.5
    bpy.context.scene.MiN_y_size = 0.5
    bpy.context.scene.MiN_z_size = 2.0
    _set_import_scale("MICROMETER_SCALE")

    dataset_model = parse_blender_ui()
    scene = Scene()

    assert scene.output_scale == pytest.approx(1e-6)
    assert dataset_model.unit_label == "µm"
    assert dataset_model.channels[0].data.affine[0][0] == pytest.approx(0.5)
    assert dataset_model.channels[0].data.affine[1][1] == pytest.approx(0.5)
    assert dataset_model.channels[0].data.affine[2][2] == pytest.approx(2.0)


def test_parse_physical_scale_mode_uses_physical_unit_label():
    prep_load("5D_5cube")
    _set_import_scale("MICROMETER_SCALE")

    dataset_model = parse_blender_ui()
    scene = Scene()

    assert scene.output_scale == pytest.approx(1e-6)
    assert dataset_model.unit_label == "µm"


def test_import_scale_selector_rescales_loaded_holder_and_axes():
    prep_load("5D_5cube")
    bpy.context.scene.MiN_unit = "MICROMETER"
    bpy.context.scene.MiN_import_scale = "MICROMETER_SCALE"

    do_load()
    holder = bpy.context.scene.MiN_reload
    holder_modifier = next(mod for mod in holder.modifiers if "Microscopy Nodes" in mod.name)
    dataset_input_scale = next(
        item
        for item in holder_modifier.node_group.interface.items_tree
        if item.item_type == "SOCKET"
        and item.in_out == "INPUT"
        and item.name == "Dataset Input Scale"
    )
    scene_output_scale = next(
        item
        for item in holder_modifier.node_group.interface.items_tree
        if item.item_type == "SOCKET"
        and item.in_out == "INPUT"
        and item.name == "Scene Output Scale"
    )

    assert tuple(holder.scale) == pytest.approx((1.0, 1.0, 1.0))
    assert get_modifier_input_socket(holder_modifier, dataset_input_scale) == pytest.approx(1e-6)
    assert get_modifier_input_socket(holder_modifier, scene_output_scale) == pytest.approx(1e-6)

    bpy.context.scene.MiN_import_scale = "MICROMETER_CENTIMETER_SCALE"

    assert tuple(holder.scale) == pytest.approx((0.01, 0.01, 0.01))
    assert get_modifier_input_socket(holder_modifier, dataset_input_scale) == pytest.approx(1e-6)
    assert get_modifier_input_socket(holder_modifier, scene_output_scale) == pytest.approx(1e-4)


def test_dataset_bbox_and_center_properties():
    dataset_model = DatasetModel(
        name="bbox-test",
        channels=[_make_channel()],
    )

    mins, maxs, extent = dataset_model.intermediate_bbox
    np.testing.assert_allclose(mins, np.array([-0.5, -0.5, -0.5]))
    np.testing.assert_allclose(maxs, np.array([3.5, 5.5, 7.5]))
    np.testing.assert_allclose(extent, np.array([4.0, 6.0, 8.0]))
    np.testing.assert_allclose(dataset_model.dataset_origin_world, np.array([0.5, 0.5, 0.5]))
    np.testing.assert_allclose(dataset_model.dataset_center_world, np.array([2.0, 3.0, 4.0]))


def test_holder_owns_import_location_and_dataset_size():
    prep_load("5D_5cube")
    bpy.context.scene.MiN_import_scale = "MICROMETER_SCALE"
    do_load()

    holder = bpy.context.scene.MiN_reload
    holder_object = DatasetState(holder=holder).holder
    dataset_size = holder_object.dataset_size
    dataset_extents = holder_object.dataset_extents
    scene_import_transform = named_attribute(holder, "scene import transform")[0]
    centered_children = [
        child
        for child in holder.children
        if "axes" in child.name.lower() or "slice cube" in child.name.lower()
    ]

    np.testing.assert_allclose(scene_import_transform, (0.5, 0.5, 0.0))
    source_min = holder_object.dataset_intermediate_bbox[0] * np.asarray(holder.scale)
    np.testing.assert_allclose(holder.location, -dataset_size * scene_import_transform)
    for child in centered_children:
        np.testing.assert_allclose(child.location, dataset_extents / 2.0)

    holder.location.x += 1.0
    bpy.context.scene.MiN_import_loc = "ZERO"

    np.testing.assert_allclose(named_attribute(holder, "scene import transform")[0], (0.0, 0.0, 0.0))
    np.testing.assert_allclose(holder.location, source_min + [1.0, 0.0, 0.0])
    for child in centered_children:
        np.testing.assert_allclose(child.location, dataset_extents / 2.0)
