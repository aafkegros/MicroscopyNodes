# Files, arrays and calibration

Start with the [import for your installation](python_running.md#which-import-do-i-use). Use `micn.open(path)` for a local file or a remote OME-Zarr URL. To inspect the available channels before loading any objects, open a model first.

```python
model = micn.DatasetModel.from_file(path)
print(list(model.sources))
model.channels = model.channels[:1]
ds = micn.load(model)
```

## Prepare an array

Use `micn.add_image(data)` for scalar images and `micn.add_labels(labels)` for integer labels. Label meshes use file storage. The defaults for 2D, 3D and 5D arrays are YX, ZYX and TCZYX. For 4D data specify `axes_order="tzyx"` for time or `channel_axis=0` for CZYX.

Native `pixel_size` uses XYZ order. The image adapter takes `scale` and `translate` in spatial array order, skipping time and channel axes. These two calls give the same spacing for a CZYX array.

```python
native = micn.DatasetModel.from_array(data, axes_order="czyx", pixel_size=(.1, .1, .4))
adapted = micn.DatasetModel.from_image(data, channel_axis=0, scale=(.4, .1, .1))
```

Use `micn.load(model)` to build the configured channels. To choose the graph yourself, start with `micn.Dataset()` and pass a path, a NumPy or Dask array, or a configuration from `model.sources` directly to `import_grid`. The [complete examples](python_examples.md) cover both workflows.

## Compare an image with a processed copy

If `raw` and `smoothed` are aligned ZYX arrays of the same shape, stack them along a new channel axis. Each channel gets its own color and opacity in the same volume.

```python
import numpy as np

ds = micn.add_image(
    np.stack([raw, smoothed]), channel_axis=0,
    channel_names=["Raw", "Smoothed"], scale=(.4, .1, .1),
    colormap=["cyan", "magma"],
)
ds.volume.channels["Smoothed"].shader.opacity = .4
```

See [raw and smoothed images](python_examples.md#raw-and-smoothed-images) for the processing step and [calibrated arrays](python_examples.md#calibrated-arrays) for translation and channel settings.

## Separate sources and visualization

Use `micn.SourceModel.from_file()` or `micn.SourceModel.from_array()` to configure a channel before creating Blender nodes. Its `.data` is a lazy Dask array. A `ChannelModel` pairs that source with the settings to use when you call `micn.load(model)`.

```python
signal = micn.SourceModel.from_file("signal.tif", name="Signal")
recipe = micn.ChannelModel(source=signal, viz=micn.ChannelVizModel(surface=True))
model = micn.DatasetModel(channels=[recipe])
assert model.sources["Signal"] is model.channels[0].source
```

`model.sources` is a read-only view over the current recipes. You can edit the source’s affine or replace a recipe before loading. A change to `recipe.viz.name` only renames the output. To import the same data with a custom graph, use the source directly.

## Scene scale and resolution

`pixel_size` gives the distance between voxels. The scene scale controls how large all datasets appear in Blender. For example, to map one micrometer to one Blender meter, set `micn.Scene.current().import_scale = "MICROMETER_SCALE"`.

Choose a resolution separately. Level 0 is the finest level in an OME-Zarr pyramid. Larger indices select coarser levels, where available.

| For | Use |
| --- | --- |
| A fixed level in RAM | `micn.open(path, resolution=0)` |
| Adaptive loading in RAM | `micn.open(path, resolution="dynamic")` |
| A persistent export | `micn.open(path, resolution=0, cache_option="PATH", cache_path=folder)` |

For a custom node tree, create the dataset with `micn.Dataset("EM", dynamic_scale=True)`. RAM is the default storage mode. The dataset controls dynamic resolution for all its imports. The `resolution` argument on `import_grid()` takes a numeric file level. If you build a tree from `model.sources`, pass `dynamic_scale=model.dynamic_scale` to the new dataset as in the [masking example](python_geometry.md#mask-an-em-volume).

With automatic viewport culling, a Scripting workspace without a visible 3D Viewport loads the uncropped region within the RAM budget. Culling resumes when a view becomes available. See [scene units and storage](python_examples.md#scene-units-and-storage) and [large datasets](tutorials/large_data.md).
