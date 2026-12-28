# Complete Blender scripts

Use these with the [Python API guide](python/python_api.md). Each block is a complete script for Blender’s Text Editor. No example directory, package installation from pip or changes to Python’s search path are needed with the development extension enabled. Run one script at a time in a fresh scene.

The scripts assume an installation from extensions.blender.org. For a ZIP installed in the default local repository, change `blender_org` to `user_default`. See [Running Python scripts](python_running.md) for other imports, standalone registration and saving a `.blend` file.

## EMBL datasets

These three examples need an internet connection. All three stream OME-Zarr data into RAM with [dynamic resolution](python_data.md#scene-scale-and-resolution).

| Example | Script |
| --- | --- |
| [Open four fluorescence channels](python/python_api.md#constructing-a-microscopy-dataset) | [rpe1.py](examples/remote/rpe1.py){download} |
| [Light a greyscale EM volume](python_shaders.md#electron-microscopy) | [dino_em.py](examples/remote/dino_em.py){download} |
| [Split the EM image with a nucleus mask](python_geometry.md#mask-an-em-volume) | [dino_masks.py](examples/remote/dino_masks.py){download} |

The remaining file and CSV demos use temporary inputs by default. Change the paths at the top to use persistent files. Save your data separately before closing Blender. RAM arrays and temporary files are session resources.

## Images, labels and an empty dataset

Three independent datasets are spaced apart for comparison.

[Download quickstart.py](examples/quickstart.py){download}

```python
--8<-- "design/python_api/examples/quickstart.py"
```

## Calibrated arrays

Compare native and convenience inputs, then load one model.

[Download calibrated.py](examples/calibrated.py){download}

```python
--8<-- "design/python_api/examples/calibrated.py"
```

## Scene units and storage

This changes the scene import scale. The file functions show alternative storage choices.

[Download scales.py](examples/scales.py){download}

```python
--8<-- "design/python_api/examples/scales.py"
```

## Raw and smoothed images

NumPy supplies the default filter. Enable the optional scikit-image path only if that library is available in Blender.

[Download processed.py](examples/processed.py){download}

```python
--8<-- "design/python_api/examples/processed.py"
```

## Independent sources

Combine two arrays without concatenating their channel axes.

[Download multiple_sources.py](examples/multiple_sources.py){download}

```python
--8<-- "design/python_api/examples/multiple_sources.py"
```

## Named objects

Place two separate volumes and an annotation mesh under one holder. Both volumes use the same channel name with independent shaders. The script replaces the membrane data and shifts just that import.

[Download named_objects.py](examples/named_objects.py){download}

```python
--8<-- "design/python_api/examples/named_objects.py"
```

## Mixed channels

Use one import for a volume and its isosurface.

[Download mixed_channels.py](examples/mixed_channels.py){download}

```python
--8<-- "design/python_api/examples/mixed_channels.py"
```

## Channel recipes

Each recipe creates an import and a channel in the same object.

[Download channel_recipes.py](examples/channel_recipes.py){download}

```python
--8<-- "design/python_api/examples/channel_recipes.py"
```

## Edit imports on an existing holder

Replacing the shared import changes both volume channels. The surface added afterwards has its own import.

[Download edit_imports.py](examples/edit_imports.py){download}

```python
--8<-- "design/python_api/examples/edit_imports.py"
```

## Masking from two files

Leave both paths empty to generate two aligned TIFFs.

[Download file_graph.py](examples/file_graph.py){download}

```python
--8<-- "design/python_api/examples/file_graph.py"
```

## Masking and replacement

Split a signal and replace the inside branch without losing its shader.

[Download masking.py](examples/masking.py){download}

```python
--8<-- "design/python_api/examples/masking.py"
```

## Project onto a surface

Sample a grid across objects and color the surface using the resulting attribute. Adjust Distance and Samples next to Threshold in the Nucleus modifier panel.

[Download projection.py](examples/projection.py){download}

```python
--8<-- "design/python_api/examples/projection.py"
```

## Measure two objects and frame the volume

Inspect the system console for the vertex means. The camera uses the evaluated surface before hiding it. These are display samples, affected by normalization and mesh sampling.

[Download evaluated.py](examples/evaluated.py){download}

```python
--8<-- "design/python_api/examples/evaluated.py"
```

## Independent shader branches

Inspect the shared volume material in the Shader Editor.

[Download shading.py](examples/shading.py){download}

```python
--8<-- "design/python_api/examples/shading.py"
```

## Build shaders from sockets

Replace a volume channel’s output, then color an ordinary Blender mesh by vertex height and display its histogram.

[Download shader_paths.py](examples/shader_paths.py){download}

```python
--8<-- "design/python_api/examples/shader_paths.py"
```

## Signed intensities

Map zero to the midpoint of a diverging palette. The display range assumes a static full-resolution image. Reapply the range after a data reload.

[Download intensity.py](examples/intensity.py){download}

```python
--8<-- "design/python_api/examples/intensity.py"
```

## Linear RGB

Mix three aligned static grids using a shared white level and the brightest component for opacity.

[Download rgb.py](examples/rgb.py){download}

```python
--8<-- "design/python_api/examples/rgb.py"
```

## Electron microscopy

Use a synthetic membrane or set IMAGE_PATH to your file. The script adds a sun for scattering.

[Download em.py](examples/em.py){download}

```python
--8<-- "design/python_api/examples/em.py"
```

## Animated tracks

Scrub frames 1–3. Each curve ends at the current time. Use track_id,t,z,y,x columns.

[Download tracks.py](examples/tracks.py){download}

```python
--8<-- "design/python_api/examples/tracks.py"
```

## Arrange instances by class

Four cubes represent labeled instances. The lookup table needs one row per integer ID starting at zero.

[Download classes.py](examples/classes.py){download}

```python
--8<-- "design/python_api/examples/classes.py"
```

## Camera and holder animation

Play frames 1–60 for a quarter turn around the holder.

[Download animation.py](examples/animation.py){download}

```python
--8<-- "design/python_api/examples/animation.py"
```
