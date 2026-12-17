import os

os.environ["MIN_TEST"] = "1"

from microscopynodes.data_model import (
    ChannelDataModel,
    ChannelModel,
    ChannelVizModel,
    DatasetModel,
)
from microscopynodes.ui import preferences


def _channel(ix, source_name=None):
    return ChannelModel(
        cache_path="",
        source_name=source_name,
        data=ChannelDataModel(
            dataset_resolution=0,
            ix=ix,
            axes_order="zyx",
            source_axes_order="czyx",
            unit="MICROMETER",
            source="test.tif",
        ),
        viz=ChannelVizModel(ix=ix),
    )


def test_import_defaults_revolve_visualization_without_repeating_names():
    dataset = DatasetModel(channels=[_channel(ix) for ix in range(3)])
    defaults = [
        ChannelVizModel(ix=0, name="DNA", volume=False, surface=True),
        ChannelVizModel(ix=1, name="Membrane", emission=False),
    ]

    dataset.apply_viz_defaults(defaults)

    assert dataset.channels[0].viz.name == "DNA"
    assert dataset.channels[0].viz.surface is True
    assert dataset.channels[1].viz.name == "Membrane"
    assert dataset.channels[1].viz.emission is False
    assert dataset.channels[2].viz.name == "Channel 2"
    assert dataset.channels[2].viz.surface is True
    assert dataset.channels[2].viz.ix == 2


def test_source_metadata_name_takes_precedence_over_preference_name():
    dataset = DatasetModel(channels=[_channel(0, source_name="DAPI")])

    dataset.apply_viz_defaults([
        ChannelVizModel(ix=0, name="Configured name", volume=False),
    ])

    assert dataset.channels[0].viz.name == "DAPI"
    assert dataset.channels[0].viz.volume is False


def test_imported_names_are_safe_without_ui_callbacks():
    labels = ["CollagenIV (TxRed)", "Ch2-T1", "Ch2/T1", "Ch2_T1_2"]
    dataset = DatasetModel(channels=[_channel(i, name) for i, name in enumerate(labels)])
    for _ in range(2):
        dataset.apply_viz_defaults([ChannelVizModel(ix=0)])
        assert [ch.name for ch in dataset.channels] == [
            "CollagenIV _TxRed_", "Ch2_T1", "Ch2_T1_2", "Ch2_T1_2_2",
        ]
        assert [ch.source_name for ch in dataset.channels] == labels


def test_preferences_fall_back_for_restricted_context(monkeypatch):
    class RestrictedContext:
        @property
        def preferences(self):
            raise RuntimeError("context is restricted")

    monkeypatch.setattr(preferences, "DEFAULT_PREFERENCES", None)

    fallback = preferences.addon_preferences(RestrictedContext())

    assert len(fallback.channels) == fallback.n_default_channels


def test_categorical_colormap_survives_resolution_switch(monkeypatch):
    from types import SimpleNamespace

    import bpy
    from cmap import Colormap
    from microscopynodes.file_to_array import gui_adapter
    from microscopynodes.file_to_array.rescaling import _rescale_channel

    scene = bpy.context.scene
    dataset = DatasetModel(channels=[_channel(0)])
    dataset.apply_viz_defaults([ChannelVizModel(ix=0, cmap=Colormap("tableau:tab10"))])
    scaled = DatasetModel(channels=[_rescale_channel(dataset.channels[0], (2, 2, 2), 1)])
    gui_adapter._fill_channel_list(dataset, scene)
    scene.MiN_enable_ui = True

    for option in (scaled, dataset):
        sizes = option.channels[0].data.affine_matrix.diagonal()[:3]
        selected = SimpleNamespace(pixel_size=sizes, len_axis=lambda axis: 1)
        monkeypatch.setattr(gui_adapter, "selected_array_option", lambda: selected)
        monkeypatch.setattr(gui_adapter, "selected_dataset_model", lambda: option)
        gui_adapter.change_array_option(scene, bpy.context)
        assert scene.MiN_channelList[0].cmap == "TAB10"
        assert option.channels[0].viz.cmap.interpolation == "nearest"
        assert option.channels[0].viz.cmap.lut(10).tolist() == Colormap("tableau:tab10").lut(10).tolist()
