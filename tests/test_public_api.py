"""Contracts used by interactive help, editors and generated API documentation."""
from functools import cached_property
from inspect import get_annotations, getdoc, isclass, isfunction, signature
from pathlib import Path
from typing import get_args, get_overloads, get_type_hints

import pytest

import microscopynodes as micn
from microscopynodes.nodes.geometry import ImportMicroscopyMeshes, ImportMicroscopyVolume


def test_scripting_signatures():
    check_hints(micn.Dataset.__init__)
    name = signature(micn.Dataset).parameters["name"]
    assert name.kind is name.KEYWORD_ONLY
    assert not hasattr(micn, "load") and not hasattr(micn, "open")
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
    assert not hasattr(micn.Dataset, "mesh") and not hasattr(micn.Dataset, "object")
    assert list(signature(micn.Dataset.multichannel).parameters) == ["self", "name"]
    assert list(signature(micn.MultiChannelObject.__call__).parameters) == ["self"]
    for module in (micn, micn.api):
        assert not hasattr(module, "update_source") and not hasattr(module, "update_affine")
    for update in (ImportMicroscopyVolume.update_source, ImportMicroscopyMeshes.update_source):
        variants = get_overloads(update)
        assert len(variants) == 3
        assert get_type_hints(variants[0])["source"] is micn.SourceModel
        assert "channel" in signature(variants[1]).parameters
        assert "scale" in signature(variants[2]).parameters
    assert not hasattr(micn.Dataset, "set_state")
    assert not hasattr(micn.MultiChannelObject, "import_node")
    assert not hasattr(micn.Dataset, "add_channel")
    assert not hasattr(micn.Dataset, "add_channels")
    assert not hasattr(micn.Dataset, "import_channel")
    assert not hasattr(micn.Dataset, "import_channels")
    for name in micn.recipes.__all__:
        recipe = getattr(micn.recipes, name)
        check_hints(recipe)
        variants = [get_type_hints(f) for f in get_overloads(recipe)]
        assert len(variants) == 5
        assert all(v["return"] is get_type_hints(recipe)["return"] for v in variants)
        model, file, *arrays = variants
        assert "channel" not in model and "axes_order" not in model
        assert "channel" in file and "axes_order" in file
        calibration = {"pixel_size", "affine", "scale", "translate"}
        assert calibration.isdisjoint(model) and calibration.isdisjoint(file)
        assert [calibration.intersection(v) for v in arrays] == [
            {"pixel_size"}, {"affine"}, {"scale", "translate"},
        ]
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


@pytest.mark.parametrize("namespace", [
    micn, micn.api, micn.recipes, micn.nodes, micn.nodes.geometry, micn.nodes.shader,
])
def test_interactive_exports(namespace):
    from rlcompleter import Completer

    assert dir(namespace) == sorted(namespace.__all__)
    completer = Completer({"module": namespace})
    matches = set(completer.attr_matches("module."))
    assert {name.removeprefix("module.").rstrip("()") for name in matches} == set(namespace.__all__)


def test_unlisted_imports_remain_accessible():
    from microscopynodes import addon_preferences, api
    from microscopynodes.nodes import node_group
    from microscopynodes.nodes.geometry import builders

    assert addon_preferences is micn.addon_preferences
    for name in api.__all__:
        assert getattr(api, name) is getattr(micn, name), name
    assert node_group is micn.nodes.node_group
    assert builders is micn.nodes.geometry.builders


def test_public_help():
    from microscopynodes.materials.editing import ShaderEdit, VolumeShaderEdit

    classes = {ShaderEdit, VolumeShaderEdit}
    for namespace in (micn, micn.api, micn.recipes, micn.nodes, micn.nodes.geometry, micn.nodes.shader):
        assert getdoc(namespace), namespace.__name__
        for name in namespace.__all__:
            item = getattr(namespace, name)
            if isfunction(item) or isclass(item):
                assert item.__doc__, name
            if isclass(item):
                classes.add(item)

    for cls in classes:
        for base in cls.__mro__:
            if not base.__module__.startswith("microscopynodes."):
                continue
            for name, value in vars(base).items():
                if name.startswith("_") and name != "__call__":
                    continue
                if isinstance(value, (property, cached_property, classmethod, staticmethod)) or isfunction(value):
                    assert value.__doc__, f"{base.__name__}.{name}"


def test_runtime_type_hints():
    for name in micn.__all__:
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
    for cls in (micn.VolumeShader, micn.MeshShader):
        assert "colormap" in get_type_hints(cls)
    for cls in (micn.VolumeBranch, micn.MeshBranch):
        assert "palette" in get_type_hints(cls.colormap.fset)
    for cls in (ImportMicroscopyVolume, ImportMicroscopyMeshes):
        check_hints(cls.affine.fget)
        check_hints(cls.update_source)
        check_hints(cls.update_affine)
    for prop in ("is_bound", "is_ram", "requested_settings", "applied_settings"):
        check_hints(getattr(ImportMicroscopyVolume, prop).fget)
    check_hints(ImportMicroscopyVolume.apply_settings)
    check_hints(ImportMicroscopyVolume.update_storage)
    assert get_type_hints(micn.VolumeChannel.import_node.fget)["return"] == ImportMicroscopyVolume | None
    assert get_type_hints(micn.MeshChannel.import_node.fget)["return"] == (
        ImportMicroscopyVolume | ImportMicroscopyMeshes | None
    )


def test_storage_and_placement_choices():
    import bpy
    from microscopynodes.models.types import CacheOption, FileCacheOption, ImportLocation

    properties = bpy.types.Scene.bl_rna.properties
    storage = set(properties["MiN_cache_option"].enum_items.keys())
    assert set(get_args(CacheOption)) == storage
    assert set(get_args(FileCacheOption)) == storage - {"IN_RAM"}
    assert set(get_args(ImportLocation)) == set(properties["MiN_import_loc"].enum_items.keys())
    placement = micn.SceneModel.model_json_schema()["properties"]["import_transform"]
    assert any(set(form.get("enum", ())) == set(get_args(ImportLocation)) for form in placement["anyOf"])
    for location in get_args(ImportLocation):
        scene = micn.SceneModel(output_scale=1., import_transform=location)
        assert isinstance(scene.import_transform, tuple)


def test_scene_scale_matches_blender_choices():
    from microscopynodes.models.units import import_scale_items

    scale = micn.Scene.import_scale
    annotation = get_type_hints(scale.fget)["return"]
    assert get_type_hints(scale.fset)["value"] == annotation
    assert set(get_args(annotation)) == {item[0] for item in import_scale_items()}


@pytest.fixture(scope="module")
def reference_site(tmp_path_factory):
    import subprocess
    import sys

    pytest.importorskip("mkdocstrings_handlers.python", reason="Install requirements-docs.txt")
    site = tmp_path_factory.mktemp("reference")
    subprocess.run(
        [sys.executable, "-m", "tests.build_reference", str(site)],
        cwd=Path(__file__).resolve().parents[1], check=True,
    )
    return site


@pytest.fixture(scope="module")
def reference_pages(reference_site):
    site = reference_site
    return {
        file.parent.name: file.read_text(encoding="utf-8")
        for file in [*(site / "api").glob("*/index.html"), site / "python_reference/index.html",
                     site / "node_reference/index.html"]
    }


@pytest.fixture(scope="module")
def reference_markdown(reference_site, reference_pages):
    path = "api/microscopynodes-api.md"
    assert f'<a download href="../{path}">' in reference_pages["python_reference"]
    return (reference_site / path).read_text(encoding="utf-8")


def test_markdown_exports_and_links(reference_markdown, reference_pages):
    import re
    import markdown

    text = reference_markdown
    rendered = markdown.markdown(text, extensions=["toc", "tables", "fenced_code"])
    ids = set(re.findall(r'id="([^"]+)"', rendered))
    links = set(re.findall(r'href="#([^"]+)"', rendered))
    assert links and links <= ids
    assert "::: " not in text and "--8<--" not in text
    names = set(micn.__all__) - {"nodes", "recipes"}
    names.update(micn.recipes.__all__)
    for kind in micn.nodes.__all__:
        names.update(getattr(micn.nodes, kind).__all__)
    for name in names:
        assert text.count(f"\n### {name}\n") == 1
        assert name.lower() in links

    html_ids = re.findall(r'id="(microscopynodes\.[^"]+)"', " ".join(reference_pages.values()))
    members = {f"{owner}.{name}" for path in html_ids
               for owner, name in [path.split(".")[-2:]] if owner[0].isupper()}
    assert set(re.findall(r"^#### `(.+?)`$", text, re.MULTILINE)) == members
    assert "channels: list[ChannelModel]" in text
    assert micn.SourceModel.model_fields["affine"].description in text
    assert getdoc(micn.VolumeChannel.grid) in text


def test_markdown_signatures(reference_markdown, reference_pages):
    import ast
    from collections import Counter
    import html
    import re

    def signatures(blocks):
        # Compare overloads after normalizing line wrapping, quotes and qualified type names.
        for block in blocks:
            for signature in block.strip().split("\n\n"):
                if re.match(r"^\w+\(", signature):
                    declaration = ast.parse(f"def {signature}: pass")
                    yield re.sub(r"\b(?:[a-zA-Z_]\w*\.)+([a-zA-Z_]\w*)", r"\1", ast.unparse(declaration))

    code = re.findall(r"```python\n(.*?)\n```", reference_markdown, re.DOTALL)
    html_code = [
        html.unescape(re.sub(r"<[^>]+>", "", block))
        for page in reference_pages.values()
        for block in re.findall(r"<pre[^>]*>(.*?)</pre>", page, re.DOTALL)
    ]
    assert Counter(signatures(code)) == Counter(signatures(html_code))


def test_markdown_node_tables(reference_markdown, reference_pages):
    import re

    for kind in micn.nodes.__all__:
        for name in getattr(micn.nodes, kind).__all__:
            section = reference_markdown.split(f"\n### {name}\n")[1].split("\n### ")[0]
            page = reference_pages[kind].split(f'<h2 id="{name.lower()}">')[1].split("<h2 ")[0]
            rows = re.findall(r"^\| `([.][io]\.\w+)` \| `([^`]+)` \|$", section, re.MULTILINE)
            expected = re.findall(r"<td><code>([.][io]\.\w+)</code></td>\s*<td><code>([^<]+)</code>", page)
            assert [(socket, value.replace(r"\|", "|")) for socket, value in rows] == expected, name
            assert section.count("import_node.update_source(") == page.count("import_node.update_source(")
    assert "`.i[0]` through `.i[count - 1]` | `ShaderSocket`" in reference_markdown


def test_reference_exports(reference_pages):
    import re

    reference = " ".join(reference_pages.values())
    for name in micn.__all__:
        if name not in ("nodes", "recipes"):
            assert reference.count(f'id="microscopynodes.{name}"') == 1, name
    for name in micn.recipes.__all__:
        assert reference.count(f'id="microscopynodes.recipes.{name}"') == 1, name
    for kind in micn.nodes.__all__:
        module = getattr(micn.nodes, kind)
        headings = re.findall(r'<h2 id="([^"]+)">', reference_pages[kind])
        assert headings == sorted(name.lower() for name in module.__all__)
        for name in module.__all__:
            group = getattr(module, name)
            if not hasattr(group, "_Inputs"):
                continue
            section = reference_pages[kind].split(f'<h2 id="{name.lower()}">')[1].split("<h2 ")[0]
            expected = {
                f".{prefix}.{socket}": " | ".join(t.__name__ for t in get_args(annotation) or (annotation,))
                for prefix, accessor in (("i", group._Inputs), ("o", group._Outputs))
                for socket, annotation in get_annotations(accessor, eval_str=True).items()
            }
            rows = re.findall(r"<td><code>(\.[io]\.[^<]+)</code></td>\s*<td><code>([^<]+)</code>", section)
            assert dict(rows) == expected, name


def test_reference_help(reference_pages):
    for page, obj in (
        ("python_reference", micn), ("node_reference", micn.nodes), ("recipes", micn.recipes),
        ("geometry", micn.nodes.geometry), ("shader", micn.nodes.shader),
        ("VolumeBranch", micn.VolumeBranch.contrast_limits),
        ("VolumeChannel", micn.VolumeChannel.grid),
        ("geometry", ImportMicroscopyVolume.affine),
        ("shader", micn.nodes.shader.MeshShaderNodes.shader),
    ):
        assert getdoc(obj).splitlines()[0] in reference_pages[page], page


def test_generated_reference(reference_pages):
    import html
    import re

    reference = " ".join(reference_pages.values())
    # Ignore syntax highlighting, type links and line wrapping.
    text = " ".join(html.unescape(re.sub(r"<[^>]*>", "", reference)).split())
    compact = text.replace(" ", "")
    for name in micn.recipes.__all__:
        prefix = f"{name}(obj:MultiChannelObject,source:"
        assert compact.count(prefix + "SourceModel,*") == 1
        assert compact.count(prefix + "FilePath,*") == 1
        assert compact.count(prefix + "Image,*") == 3
    assert "Dataset(data:DatasetModel|Mapping[str,Any])" in compact
    assert "Dataset(data:FilePath,*," in compact and "Dataset(data:Image,*," in compact
    assert "Dataset(*,channels:Sequence[SourceModel|ChannelModel]" in compact
    assert "objects:Mapping[str,MultiChannelObject]" in compact
    assert "import_scale:ImportScale" in compact and "ImportScale=Literal[" in compact
    assert "FileCacheOption=Literal[" in compact
    assert "Sampling=Literal[" in compact and "Triquadratic" in compact
    assert "TimeUnit=Literal[" in compact and "MathOperation=Literal[" in compact
    assert "contrast_input:FloatSocket" in compact
    assert "import_node:ImportMicroscopyVolume|ImportMicroscopyMeshes|None" in compact
    assert "update_source(node:" not in compact
    assert "add_channel(name:str,*,mesh:" in compact
    assert "add_channel(name:str,*,grid:" in compact
    assert "object:Object" in compact and "channels:list[ChannelModel]" in compact
    assert micn.SourceModel.model_fields["affine"].description in text
    assert "_apply_batch" not in text and "_defaults:" not in text

    for cls in (ImportMicroscopyVolume, ImportMicroscopyMeshes):
        section = reference_pages["geometry"].split(f'<h2 id="{cls.__name__.lower()}">')[1].split("<h2 ")[0]
        assert section.count("import_node.update_source(") == len(get_overloads(cls.update_source)) == 3
    assert compact.count("import_node.update_affine(") == 2
    assert compact.count("import_node.update_storage(") == 1
    assert "import_node.apply_settings()" in compact
    assert "<code>.is_bound</code>" in reference_pages["geometry"]
    assert "<code>.requested_settings</code>" in reference_pages["geometry"]
    assert "<code>.cache_option</code>" in reference_pages["geometry"]
    assert "<code>.i.mask</code>" in reference_pages["geometry"]
    assert "<code>.o.inside_mask</code>" in reference_pages["geometry"]
    assert "<code>.i[count - 1]</code>" in reference_pages["shader"]
