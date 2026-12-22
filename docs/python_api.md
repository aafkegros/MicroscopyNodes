# Python API

You can open a file from Python, pick up a dataset you imported in the panel, or build a node tree from scratch. All three give you a `Dataset` that works directly on the objects in your Blender scene.

!!! info
    These examples use the **4.0 development version** of Microscopy Nodes.

## Run a script in Blender

Start with [Running Python scripts](python_running.md) to choose the right import for your installation. It covers the Scripting workspace, the Python Console, background jobs and standalone Python, including how to [save a Blender scene](python_running.md#blender-from-a-terminal).

For a first try, open **Scripting**, click **New** in the Text Editor and paste the complete example below. Check the import and press ++alt+p++ over the editor.

## Try a multichannel image

This complete script opens the [RPE1 image](https://s3.embl.de/microscopynodes/RPE1_4x.zarr) directly from EMBL. With `resolution="dynamic"`, Microscopy Nodes chooses the level of detail within the available RAM budget. Run the script once in a fresh scene, then switch to **Rendered** view.

[Download rpe1.py](examples/remote/rpe1.py){download}

```python
--8<-- "design/python_api/examples/remote/rpe1.py"
```

To see the DNA stain on its own, run the following lines in the same script after opening the image.

```python
for name, channel in ds.volume.channels.items():
    channel.visible = name == "DAPI"

ds.volume.channels["DAPI"].shader.colormap = "inferno"
```

The same controls work on a dataset already in Blender. Select its holder in the Outliner and use `ds = micn.Dataset.from_holder(bpy.context.active_object)` after importing `bpy`.

## More examples

| If you have… | Start here |
| --- | --- |
| An array, a segmentation or a multiscale file | [Files, arrays and calibration](python_data.md) |
| A dataset in the Outliner | [Objects, sources and channels](python_objects.md) |
| A signed image, RGB image or EM volume | [Materials and shaders](python_shaders.md) |
| A mask or a surface to project onto | [Geometry Nodes](python_geometry.md) |
| A mesh to measure or tracks to animate | [Measurements and animation](python_animation.md) |

The [complete scripts](python_examples.md) run independently. For argument names, defaults and socket types, see the [API reference](python_reference.md) and [node groups](node_reference.md).
