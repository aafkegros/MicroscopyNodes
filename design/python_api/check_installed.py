"""Run inside a disposable Blender profile with the extension enabled in user_default."""
import inspect
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np
from mathutils import Vector
import bl_ext.user_default.microscopynodes as micn

EXAMPLES = Path(__file__).parent / "examples"


def render(ds, path):
    """Render a small CPU image and verify that the foreground contains detail."""
    scene = bpy.context.scene
    bpy.context.view_layer.update()
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    size = max(ds.holder.dataset_size)
    center = ds.holder.object.matrix_world @ Vector(ds.holder.dataset_extents / 2)
    camera.location = center + Vector((0, 0, 2 * size))
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = size * 1.1
    camera.data.clip_start = size / 1000
    camera.data.clip_end = size * 5
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 2
    scene.cycles.use_denoising = False
    scene.render.resolution_x = scene.render.resolution_y = 64
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(str(path))
    try:
        pixels = np.array(image.pixels[:]).reshape(-1, 4)[:, :3]
        assert np.isfinite(pixels).all() and np.ptp(pixels, axis=0).max() > .01, path
    finally:
        bpy.data.images.remove(image)


def check(directory):
    import tifffile

    assert bpy.app.background and hasattr(bpy.context.scene, "MiN_reload")
    assert Path(micn.__file__).with_name("py.typed").exists()
    assert "microscopynodes" not in sys.modules
    for name in micn.api.__all__:
        assert getattr(micn, name) is getattr(micn.api, name)
    for call, factory in [(micn.open, micn.DatasetModel.from_file),
                          (micn.add_image, micn.DatasetModel.from_image),
                          (micn.add_labels, micn.DatasetModel.from_labels)]:
        assert list(inspect.signature(call).parameters.values())[:-1] == list(
            inspect.signature(factory).parameters.values())

    paths = [str(directory / f"{name}.tif") for name in ("mask", "signal")]
    data = np.arange(4096, dtype="float32").reshape(16, 16, 16)
    for path, plane in zip(paths, [(data > 2000).astype("float32"), data]):
        tifffile.imwrite(path, plane, metadata={"axes": "ZYX"}, photometric="minisblack")

    for script in sorted(EXAMPLES.glob("*.py")):
        name = script.stem
        print("Checking", name, flush=True)
        bpy.ops.wm.read_homefile(use_empty=True)
        micn.addon_preferences().ram_view = "NONE"
        # A pasted Blender text block has no sibling modules or filesystem path.
        result = {"__name__": "__main__"}
        # This temporary ZIP installation uses the local Blender repository.
        code = script.read_text().replace("bl_ext.blender_org.microscopynodes", micn.__name__)
        exec(compile(code, script.name, "exec"), result)
        if "micn" in result:
            assert result["micn"] is micn
        if name in ("masking", "projection"):
            render(result["ds"], directory / f"{name}.png")
        if name == "classes":
            result["class_layout"](str(EXAMPLES / "classes.csv"))
        if name == "tracks":
            result["track_group"](str(EXAMPLES / "tracks.csv"))
        if name == "em":
            result["open_em"](paths[1])
        if name == "file_graph":
            result["masked_signal"](paths[1], paths[0])
        if name == "scales":
            result["calibrated_scene"]()
            result["streaming"](paths[1])
            result["fixed_level"](paths[1])
            result["exported"](paths[1], directory)
        if name == "rgb":
            result["rgb_group"]()
        if name == "quickstart":
            result["native"](paths[1])
            result["convenient"](paths[1])
    assert "microscopynodes" not in sys.modules
    print("Installed API examples passed", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
