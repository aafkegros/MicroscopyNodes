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

### Mix resolutions in one tree

Each `import_grid()` call sets **Scale Mode** on its own Blender node. In RAM, leaving out `resolution` or passing `None` selects dynamic sampling, just like `"dynamic"`. An integer pins the node to that level even if the dataset uses dynamic sampling for its default channels.

```python
ds = micn.Dataset()
with ds.volume() as volume:
    signal = volume.import_grid(path, channel=0, resolution="dynamic")
    mask = volume.import_grid(path, channel=1, resolution=0)
    volume.add_channel("Signal", grid=signal.o.grid)
    volume.add_channel("Mask", grid=mask.o.grid)
```

A fixed level must fit the RAM budget for the requested region. Dynamic sampling can use coarser levels or increase the sampling stride. For arrays, use `resolution=0` to keep the original sampling. The separate `scale` argument sets physical pixel spacing.

A configured `SourceModel` already has a reference level. Use `resolution=source.dataset_resolution` to pin it or pass the file path to select another level. File-backed caches always use a fixed level. Omit `resolution` to use the source level or specify a numeric file level. Explicit `"dynamic"` requires RAM.

With automatic viewport culling, a Scripting workspace without a visible 3D Viewport loads the uncropped region within the RAM budget. Culling resumes when a view becomes available. See [scene units and storage](python_examples.md#scene-units-and-storage) and [large datasets](tutorials/large_data.md).
