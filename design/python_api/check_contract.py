"""Check the design against local sources without importing Blender or running examples."""
import ast
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
EXT = ROOT.parents[1] / "microscopynodes"
GROUPS = EXT / "min_nodes/geo_nodes"
STUBS = ROOT / "stubs/microscopynodes"


def parse(path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def member(tree, name):
    return next(node for node in tree.body if getattr(node, "name", None) == name)


def signature(function):
    return ast.dump(function.args)


def check_adapters():
    public = parse(STUBS / "__init__.pyi")
    model = member(parse(STUBS / "models.pyi"), "DatasetModel")
    for shortcut, factory in [
        ("open", "from_file"), ("add_image", "from_image"), ("add_labels", "from_labels")
    ]:
        call = member(public, shortcut)
        constructor = member(model, factory)
        assert call.args.kwonlyargs.pop().arg == "visualize"
        assert call.args.kw_defaults.pop().value is True
        assert constructor.args.args.pop(0).arg == "cls"
        assert signature(call) == signature(constructor), shortcut
        assert call.returns.id == "Dataset" and constructor.returns.id == "DatasetModel"


def check_groups():
    design = parse(STUBS / "geometry.pyi")
    for name, path in [
        ("MaskGrid", "masking/nodeMaskGrid.py"),
        ("ProjectGridToMesh", "measure/nodeProjectGridToMesh.py"),
        ("ImportMicroscopyVolume", "utilities/import_microscopy_volume.py"),
    ]:
        source = parse(GROUPS / path)
        proposed = member(design, name)
        if name != "ImportMicroscopyVolume":  # supplied by import_grid()
            assert signature(member(proposed, "__init__")) == signature(
                member(member(source, name), "__init__")
            ), name
        outputs = next(field.annotation.id for field in proposed.body
                       if isinstance(field, ast.AnnAssign) and field.target.id == "o")
        typed = {field.target.id for field in member(design, outputs).body
                 if isinstance(field, ast.AnnAssign)}
        actual = {node.args[0].value.lower().replace(" ", "_") for node in ast.walk(source)
                  if isinstance(node, ast.Call) and ast.unparse(node.func).startswith("tree.outputs.")}
        assert actual == typed, (name, actual, typed)


def check_nodebpy():
    wheels = list((EXT / "wheels").glob("nodebpy-530.0.3-*.whl"))
    if not wheels:
        print("Skipped optional nodebpy check (local 530.0.3 wheel unavailable)")
        return
    with ZipFile(wheels[0]) as wheel:
        exports = wheel.read("nodebpy/builder/__init__.py").decode()
        for stub in STUBS.glob("*.pyi"):
            for node in parse(stub).body:
                if isinstance(node, ast.ImportFrom) and node.module == "nodebpy.builder":
                    for alias in node.names:
                        assert alias.name in exports, alias.name
        shader = next(wheel.read(path).decode() for path in wheel.namelist()
                      if path.startswith("nodebpy/nodes/shader/") and path.endswith(".py")
                      and b"class VolumeAbsorption(" in wheel.read(path))
        section = shader.split("class VolumeAbsorption(", 1)[1].split("\nclass ", 1)[0]
        for field in ("color: InputColor", "density: InputFloat", "volume: ShaderSocket"):
            assert field in section, field


if __name__ == "__main__":
    for pattern in ("**/*.py", "**/*.pyi"):
        for path in ROOT.glob(pattern):
            parse(path)
    check_adapters()
    check_groups()
    check_nodebpy()
    print("Syntax, adapter parity and group interfaces passed")
