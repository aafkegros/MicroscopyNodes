"""Check the design against local sources without importing Blender or running examples."""
import ast
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
EXT = ROOT.parents[1] / "microscopynodes"
GROUPS = EXT / "nodes"
STUBS = ROOT / "stubs/microscopynodes"


def parse(path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def member(tree, name):
    return next(node for node in tree.body if getattr(node, "name", None) == name)


def signature(function):
    # The design stubs use shorter names for these two public argument types.
    aliases = {"FilePath": "Path", "CacheOption": "Cache"}
    for node in ast.walk(function.args):
        if isinstance(node, ast.Name):
            node.id = aliases.get(node.id, node.id)
    return ast.dump(function.args)


def check_adapters():
    def dataset_signatures(path):
        cls = member(parse(path), "Dataset")
        return [signature(fn) for fn in cls.body if isinstance(fn, ast.FunctionDef)
                and fn.name == "__init__" and fn.decorator_list]

    constructors = dataset_signatures(EXT / "blender_state/dataset.py")
    assert constructors and constructors == dataset_signatures(STUBS / "scene.pyi")
    public = parse(STUBS / "__init__.pyi")
    model = member(parse(STUBS / "models.pyi"), "DatasetModel")
    runtime = parse(EXT / "api/api.py")
    dataset = member(parse(EXT / "data_model.py"), "DatasetModel")
    source = member(parse(EXT / "data_model.py"), "SourceModel")
    source_stub = member(parse(STUBS / "models.pyi"), "SourceModel")
    for factory in ("from_array", "from_file", "affine_from_pixel_size"):
        assert signature(member(source, factory)) == signature(member(source_stub, factory)), factory
    assert signature(member(dataset, "from_array")) == signature(member(model, "from_array"))
    assert signature(member(dataset, "from_file")) == signature(member(model, "from_file"))
    for shortcut, factory in [
        ("add_image", "from_image"), ("add_labels", "from_labels")
    ]:
        call = member(public, shortcut)
        constructor = member(model, factory)
        assert signature(call) == signature(member(runtime, shortcut)), shortcut
        assert signature(constructor) == signature(member(dataset, factory)), factory
        assert constructor.args.args.pop(0).arg == "cls"
        assert signature(call) == signature(constructor), shortcut
        assert call.returns.id == "Dataset" and constructor.returns.id == "DatasetModel"


def check_groups(kind, required):
    """Check the public exports and the type-only views of the native accessors."""
    namespace = parse(EXT / f"nodes/{kind}/__init__.py")
    exports = {item.name: statement.module for statement in namespace.body
               if isinstance(statement, ast.ImportFrom) for item in statement.names}
    public = next(ast.literal_eval(stmt.value) for stmt in namespace.body
                  if isinstance(stmt, ast.Assign) and stmt.targets[0].id == "__all__")
    assert set(public) == set(exports)
    assert required <= set(public)
    for name, module in exports.items():
        path = GROUPS.joinpath(kind, *module.split(".")).with_suffix(".py")
        group = member(parse(path), name)
        if kind == "shader" and module in {"paths", "histogram"}:
            assert ast.get_docstring(group), name
            if isinstance(group, ast.FunctionDef):
                assert group.returns and all(arg.annotation for arg in (*group.args.args, *group.args.kwonlyargs)), name
            continue
        assert any(ast.unparse(base) == f"Custom{kind.title()}Group" for base in group.bases), name
        assert ast.get_docstring(group), name
        constructor = member(group, "__init__")
        assert all(arg.annotation for arg in (*constructor.args.args[1:], *constructor.args.kwonlyargs)), name
        hints = next(node for node in group.body if isinstance(node, ast.If)
                     and ast.unparse(node.test) == "TYPE_CHECKING")
        for key, accessor in (("i", "_Inputs"), ("o", "_Outputs")):
            assert ast.unparse(member(hints, key).returns) == accessor, name
            assert ast.unparse(member(group, accessor).bases[0]) == "SocketAccessor", name
            assert not any(isinstance(node, ast.FunctionDef) and node.name == key
                           for node in group.body), f"{name} overrides the runtime accessor"


def check_nodebpy():
    wheels = list((EXT / "wheels").glob("nodebpy-530.0.3-*.whl"))
    if not wheels:
        print("Skipped optional nodebpy check (local 530.0.3 wheel unavailable)")
        return
    with ZipFile(wheels[0]) as wheel:
        exports = wheel.read("nodebpy/builder/__init__.py").decode()
        for path in (*STUBS.rglob("*.pyi"), *GROUPS.rglob("*.py")):
            for node in parse(path).body:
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
    check_groups("geometry", {
        "MaskGrid", "ProjectGridToMesh", "ImportMicroscopyVolume",
        "ScaleGrid", "GridVerts", "ScaleBox", "Crosshatch",
    })
    check_groups("shader", {
        "AddShaders", "ElementWiseCompare", "MicroscopyShading", "VolumeAlpha",
        "NormalizeLuminance", "FilterGeometryByAttribute", "IgnoreExtremes",
        "RemapObjectID", "SliceCube", "volume_shader", "mesh_shader",
        "VolumeShaderNodes", "MeshShaderNodes", "draw_histogram", "set_histogram",
    })
    check_nodebpy()
    print("Syntax, adapter parity and group interfaces passed")
