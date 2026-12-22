# Running Python scripts

For your first script, open the **Scripting** workspace in Blender. You can see the result straight away and keep editing the scene by hand. To build a scene from a terminal, you can run the same file with Blender in the background.

| Where you run the code | Which scene you edit | How to keep the result |
| --- | --- | --- |
| [Scripting workspace](#scripting-workspace) | The open Blender file | **File > Save As** |
| [Python Console](#python-console) | The open Blender file, one line at a time | **File > Save As** |
| [Blender from a terminal](#blender-from-a-terminal) | A new Blender process, optionally with a starting file | Save the scene in the script |
| [Standalone Python](#standalone-python) | A scene in the Python process using `bpy` | Save the scene in the script |

These examples use the **4.0 development version** of Microscopy Nodes.

## Which import do I use?

In Blender, the import path depends on the repository where you installed the extension. Enable Microscopy Nodes in **Edit > Preferences > Add-ons**. Choose **one** of the following imports. The rest of the guide uses `micn` for all three.

=== "Blender Extensions"

    For an installation from extensions.blender.org in Blender’s default online repository.

    ```python
    import bl_ext.blender_org.microscopynodes as micn
    ```

=== "Local ZIP"

    For **Install from Disk** into the default local repository.

    ```python
    import bl_ext.user_default.microscopynodes as micn
    ```

=== "Standalone Python"

    For a Python environment with the project and its dependencies installed. [Register it once](#standalone-python) before creating the scene.

    ```python
    import microscopynodes as micn
    ```

??? question "Which repository did I install into?"

    In Blender’s Python Console, run the following to see the module names of enabled copies. Use the printed name after `import` and add `as micn`.

    ```python
    import bpy
    print([a.module for a in bpy.context.preferences.addons if a.module.endswith("microscopynodes")])
    ```

    An empty list means Blender has no enabled copy under that name. Check **Preferences > Add-ons**. Custom [extension repositories](https://docs.blender.org/manual/en/latest/advanced/extensions/addons.html) can have a different name between `bl_ext` and `microscopynodes`.

## Scripting workspace

1. Open **Scripting** and click **New** in the [Text Editor](https://docs.blender.org/manual/en/latest/editors/text_editor.html). For a [downloaded example](python_examples.md), choose **Open** instead.
2. Check the import at the top. For a new script, try the following with your own image path.
3. With the pointer over the Text Editor, press ++alt+p++ or click **Run Script**. Switch to **Rendered** view to see the volume.

```python
import bl_ext.blender_org.microscopynodes as micn

ds = micn.open("/path/to/image.ome.tif")
```

Running this again creates another dataset. To edit the one you just loaded, select its holder in the Outliner and try the console below.

Use **File > Save As** in Blender’s main menu to save the scene as a `.blend` file. **Text > Save As** in the Text Editor saves the Python source as a `.py` file.

## Python Console

Hover over an editor and press ++shift+f4++ to open the [Python Console](https://docs.blender.org/manual/en/latest/editors/python_console.html). Enter these lines one at a time. The console has its own variables, so import `micn` here too.

```python
import bpy
import bl_ext.blender_org.microscopynodes as micn
ds = micn.Dataset.from_holder(bpy.context.active_object)
list(ds.objects)
list(ds.volume.channels)
```

For a dataset with a volume, try `next(iter(ds.volume.channels.values())).shader.opacity = 0.5`. The material changes in the open scene. See [objects, sources and channels](python_objects.md) for more controls.

## Blender from a terminal

If you already use the extension in Blender, this is the easiest way to run a script without opening a window. Save the following as `build_scene.py`. Choose the [same extension import](#which-import-do-i-use) you use in Blender. Put an image called `image.ome.tif` in your home directory or change the input path.

```python
from pathlib import Path
import bpy
import bl_ext.blender_org.microscopynodes as micn

image = Path.home() / "image.ome.tif"
output = image.with_name("scene.blend")
if output.exists():
    raise FileExistsError(output)

ds = micn.open(image, cache_option="PATH", cache_path=image.parent / "micn_cache")
bpy.ops.wm.save_as_mainfile(filepath=str(output))
print(bpy.data.filepath)
```

From the directory containing the script, run the following. Substitute the path to your Blender executable if `blender` is unavailable in your terminal.

```bash
blender --background --python-exit-code 1 --python build_scene.py
```

To start with an existing scene, put the input file **before** the script. Blender processes [command-line arguments](https://docs.blender.org/manual/en/latest/advanced/command_line/arguments.html) in order. The script above writes a separate `scene.blend` beside the image and stops if that file already exists.

```bash
blender --background template.blend --python-exit-code 1 --python build_scene.py
```

## Standalone Python

You can also run `python build_scene.py` from a terminal or IDE. Here [Blender runs as a Python module](https://docs.blender.org/api/current/info_advanced_blender_as_bpy.html). The extension installed in the Blender application is separate from this Python environment.

For a source checkout, use a fresh Python 3.13.13 environment and run the following from the repository root. The project dependencies include `bpy` 5.2.0.

```bash
python -m pip install .
```

In `build_scene.py` above, replace the `bl_ext` import with these lines. Keep `import bpy` and the rest of the script, including the save call.

```python
import microscopynodes as micn

micn.register()
```

```bash
python build_scene.py
```

Register once per Python process. Blender handles registration for enabled extensions. In an interactive Python session, call `micn.unregister()` when you have finished working with the scene.

## Reopening the scene

Open `scene.blend` in Blender with Microscopy Nodes enabled. The [save call](https://docs.blender.org/api/current/bpy.ops.wm.html#bpy.ops.wm.save_as_mainfile) writes the Blender objects, node trees, materials and animation. The example uses `cache_option="PATH"` to export the image data to `micn_cache`. Keep the cache available at the paths used by the scene.

For [dynamic resolution in RAM](python_data.md#scene-scale-and-resolution), use `ds = micn.open(image, resolution="dynamic")` instead. Saving the scene preserves the graph and file references. RAM buffers disappear when the process exits. Keep the original file or URL accessible for **Update Data**. Export arrays created in Python to persistent storage before closing the session if you need them again.
