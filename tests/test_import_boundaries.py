"""Direct Python imports across the extension. Run this file to print the inventory."""
import ast
from collections import defaultdict
from importlib.util import resolve_name
from pathlib import Path


PACKAGE = Path(__file__).resolve().parents[1] / "microscopynodes"


def _runtime_nodes(node):
    if isinstance(node, ast.If) and ast.unparse(node.test) in ("TYPE_CHECKING", "typing.TYPE_CHECKING"):
        for child in node.orelse:
            yield from _runtime_nodes(child)
        return
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        yield node
    for child in ast.iter_child_nodes(node):
        yield from _runtime_nodes(child)


def imports():
    """Include local imports, skip type-only branches and leave dynamic loads to worker tests."""
    for path in sorted(PACKAGE.rglob("*.py")):
        parts = path.relative_to(PACKAGE).with_suffix("").parts
        module = ".".join(parts).removesuffix(".__init__")
        package = ".".join((PACKAGE.name, *parts[:-1]))
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in _runtime_nodes(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    yield module, alias.name
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = resolve_name("." * node.level + (node.module or ""), package)
                    for alias in node.names:
                        target = base if node.module else f"{base}.{alias.name}"
                        yield module, "." + target.removeprefix(PACKAGE.name + ".")
                else:
                    yield module, node.module


def test_extension_imports_are_relocatable():
    # Blender supplies the extension prefix. Never load a second top-level copy.
    forbidden = {"microscopynodes", "bl_ext", "design", "tests"}
    assert not [(src, dst) for src, dst in imports() if dst.split(".")[0] in forbidden]


def test_relative_import_paths_exist():
    """Catch stale paths in deferred imports and type annotations after module moves."""
    modules = {
        ".".join(path.relative_to(PACKAGE.parent).with_suffix("").parts).removesuffix(".__init__")
        for path in PACKAGE.rglob("*.py")
    }
    for path in PACKAGE.rglob("*.py"):
        package = ".".join(path.parent.relative_to(PACKAGE.parent).parts)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level:
                # "from . import X" can refer to a package export or a submodule.
                base = resolve_name("." * node.level + (node.module or ""), package)
                assert base in modules, f"{path}:{node.lineno} imports missing module {base}"


def test_only_package_root_imports_api_exports():
    assert {src for src, dst in imports() if dst == ".api"} == {"__init__"}


def test_configuration_models_are_independent_of_preparation():
    # GUI defaults still come from preferences in the file factories.
    forbidden = {
        "bpy", "nodebpy", "databpy", ".importing", ".api", ".dataset", ".scene",
        ".objects", ".materials", ".blender", ".nodes", ".io.cache",
    }
    assert not [
        (src, dst) for src, dst in imports()
        if src == "models" or src.startswith("models.")
        if any(dst == name or dst.startswith(name + ".") for name in forbidden)
    ]


def test_data_modules_do_not_import_blender_or_the_gui():
    modules = {
        "io.arrays", "io.histogram", "io.metadata", "io.rescaling", "io.readers",
        "io.cache.artifacts", "streaming.multiscale", "streaming.reader_worker", "streaming.reader_process",
    }
    forbidden = {
        "bpy", "bmesh", "nodebpy", "databpy", ".ui", ".nodes", ".api", ".dataset",
        ".scene", ".objects", ".materials", ".blender",
    }
    edges = list(imports())
    # A move must update the inventory rather than silently dropping coverage.
    assert modules <= {src for src, _ in edges}
    assert not [
        (src, dst) for src, dst in edges
        if src in modules or src.startswith("io.readers.")
        if any(dst == name or dst.startswith(name + ".") for name in forbidden)
    ]


if __name__ == "__main__":
    edges = defaultdict(set)
    for src, dst in imports():
        owner = src.split(".")[0]
        if dst.startswith("."):
            target = dst[1:].split(".")[0]
            if target != owner:
                edges[owner].add(target)
    for owner in sorted(edges):
        print(f"{owner} -> {', '.join(sorted(edges[owner]))}")
