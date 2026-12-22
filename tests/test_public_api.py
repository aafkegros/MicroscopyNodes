"""Contracts used by interactive help, editors and generated API documentation."""
from functools import cached_property
from inspect import isfunction, signature
from pathlib import Path
from typing import get_args, get_overloads, get_type_hints

import pytest

import microscopynodes as micn
from microscopynodes.nodes.geometry import ImportMicroscopyMeshes, ImportMicroscopyVolume


def test_scripting_signatures():
    assert list(signature(micn.Dataset).parameters) == ["name", "cache_option", "cache_path", "dynamic_scale"]
    assert list(signature(micn.Scene).parameters) == ["scene"]
    assert list(signature(micn.MultiChannelObject).parameters) == ["obj"]
    assert list(signature(micn.Dataset.update).parameters) == ["self", "model", "update_data", "update_settings"]
    assert not hasattr(micn, "Source")
    assert not hasattr(micn, "ImportedSource")
    assert not hasattr(micn.Dataset, "sources")
    assert isinstance(micn.MultiChannelObject.channels, property)
    assert isinstance(micn.MultiChannelObject.bundle_socket, property)
    assert not hasattr(micn.MultiChannelObject, "bundle")
    for cls in (micn.VolumeChannel, micn.MeshChannel):
        assert not hasattr(cls, "source")
    for update in (micn.update_source, ImportMicroscopyVolume.update_source, ImportMicroscopyMeshes.update_source):
        assert get_type_hints(update)["source"] is micn.SourceModel
    assert not hasattr(micn.Dataset, "set_state")
    assert not hasattr(micn.MultiChannelObject, "import_node")
    add = micn.MultiChannelObject.add_channel
    assert len(get_overloads(add)) == 2
    for func in [add, *get_overloads(add)]:
        assert "_defaults" not in signature(func).parameters


@pytest.mark.parametrize("model", [
    micn.SceneModel, micn.SourceModel, micn.ChannelVizModel, micn.ChannelModel, micn.DatasetModel,
])
def test_model_descriptions(model):
    fields = model.model_json_schema()["properties"]
    assert fields
    assert all(field.get("description") for field in fields.values())


def check_hints(func):
    for variant in [func, *get_overloads(func)]:
        hints = get_type_hints(variant)
        assert "return" in hints, variant
        assert set(signature(variant).parameters) - {"self", "cls"} <= hints.keys(), variant


def test_runtime_type_hints():
    for name in micn.api.__all__:
        func = getattr(micn, name)
        if isfunction(func):
            check_hints(func)
    for cls in (micn.Dataset, micn.Scene, micn.MultiChannelObject, micn.ChannelInput,
                micn.VolumeChannel, micn.MeshChannel, micn.VolumeBranch,
                micn.MeshBranch, micn.DatasetModel, micn.SourceModel, micn.ChannelModel,
                micn.ChannelVizModel, micn.SceneModel):
        for base in cls.__mro__:
            if not base.__module__.startswith("microscopynodes."):
                continue
            for name, value in vars(base).items():
                if (name.startswith("_") and name != "__call__") or name == "model_post_init":
                    continue
                if isinstance(value, property):
                    check_hints(value.fget)
                elif isinstance(value, cached_property):
                    check_hints(value.func)
                elif isinstance(value, (classmethod, staticmethod)):
                    check_hints(value.__func__)
                elif isfunction(value):
                    check_hints(value)
    for cls in (ImportMicroscopyVolume, ImportMicroscopyMeshes):
        check_hints(cls.affine.fget)
        check_hints(cls.update_source)
        check_hints(cls.update_affine)
    assert get_type_hints(micn.VolumeChannel.import_node.fget)["return"] == ImportMicroscopyVolume | None
    assert get_type_hints(micn.MeshChannel.import_node.fget)["return"] == (
        ImportMicroscopyVolume | ImportMicroscopyMeshes | None
    )


def test_scene_scale_matches_blender_choices():
    from microscopynodes.handle_blender_structs.units import import_scale_items

    scale = micn.Scene.import_scale
    annotation = get_type_hints(scale.fget)["return"]
    assert get_type_hints(scale.fset)["value"] == annotation
    assert set(get_args(annotation)) == {item[0] for item in import_scale_items()}


def test_generated_reference():
    from mkdocs_macros import _python_reference

    reference = _python_reference(Path(micn.__file__).parent)
    for name in micn.api.__all__:
        if name == "Contrast":
            assert "Contrast = " in reference
        elif isfunction(getattr(micn, name)):
            assert f"micn.{name}(" in reference
        else:
            assert f"## {name}\n" in reference
    assert "objects: Mapping[str, MultiChannelObject[VolumeChannel] | MultiChannelObject[MeshChannel]]" in reference
    assert "import_scale: ImportScale" in reference and "ImportScale = Literal[" in reference
    assert "## ShaderEdit" in reference and "## VolumeShaderEdit" in reference
    assert "contrast_input: FloatSocket" in reference
    assert "import_node: ImportMicroscopyVolume | ImportMicroscopyMeshes | None" in reference
    assert "micn.update_source(node: ImportNode, source: SourceModel) -> Import" in reference
    assert "source: ImportMicroscopyVolume | ImportMicroscopyMeshes | None" not in reference
    assert "add_channel(name: str, *, mesh:" in reference
    assert "add_channel(name: str, *, grid:" in reference
    assert micn.SourceModel.model_fields["affine"].description in reference
    assert "_apply_batch" not in reference and "_defaults:" not in reference
