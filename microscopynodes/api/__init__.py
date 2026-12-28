"""Public models, Blender wrappers and array helpers exported at the package root.

Use `DatasetModel` and `SourceModel` for configuration, `Dataset` for live
Blender access and `add_image` or `add_labels` for array-axis calibration.
"""
from .api import add_image, add_labels
from ..data_model import (
    ChannelModel, ChannelVizModel, Contrast, DatasetModel, MeshShader, SceneModel, SourceModel,
    VolumeShader,
)
from ..blender_state import Dataset, Scene
from ..blender_objects.multichannel import MultiChannelObject
from ..blender_objects.channel_inputs import ChannelInput
from ..blender_objects.channels import MeshChannel, VolumeChannel
from ..blender_objects.styles import MeshBranch, VolumeBranch

__all__ = [
    "add_image", "add_labels",
    "ChannelModel", "ChannelVizModel", "Contrast", "DatasetModel",
    "SceneModel", "SourceModel", "Dataset", "Scene", "MultiChannelObject",
    "ChannelInput", "MeshChannel", "VolumeChannel", "MeshBranch", "VolumeBranch",
    "MeshShader", "VolumeShader",
]


def __dir__() -> list[str]:
    return sorted(__all__)
