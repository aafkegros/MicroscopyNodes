from types import SimpleNamespace

from microscopynodes.nodes.geometry import builders


def _cache_dir_written_to_import_node(cache_dir):
    socket = SimpleNamespace(type="STRING", default_value=None)
    import_node = SimpleNamespace(
        inputs={"cache_dir": socket},
        label=None,
    )
    constructor = {"cache_dir": cache_dir}
    builders._write_import_inputs(import_node, constructor)
    return socket.default_value, constructor


def test_project_root_cache_dir_is_stored_as_blender_relative(monkeypatch):
    monkeypatch.setattr(
        "microscopynodes.nodes.geometry.builders.bpy.path.relpath",
        lambda path: "//." if path == "/project" else "//../cache",
    )
    value, constructor = _cache_dir_written_to_import_node("/project")

    assert value == "/"
    assert constructor["cache_dir"] == "/project"


def test_non_project_cache_dir_remains_absolute(monkeypatch):
    monkeypatch.setattr(
        "microscopynodes.nodes.geometry.builders.bpy.path.relpath",
        lambda path: "//../cache",
    )
    value, _ = _cache_dir_written_to_import_node("/cache")

    assert value == "/cache"


def test_cache_dir_on_another_windows_drive_remains_absolute(monkeypatch):
    def different_drive(path):
        raise ValueError("path is on mount 'C:', start on mount 'D:'")

    monkeypatch.setattr(
        "microscopynodes.nodes.geometry.builders.bpy.path.relpath",
        different_drive,
    )
    value, _ = _cache_dir_written_to_import_node("C:\\cache")

    assert value == "C:\\cache"
