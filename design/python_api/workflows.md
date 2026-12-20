# Ten workflows to guide the Python API

These examples separate what the extension knows about a dataset from work a script can already do with Blender or another library. Add [examples](examples/) to the script search path for the helper imports. Run Blender examples with the extension registered. Use `import microscopynodes as micn` in a checkout. The [API guide](README.md) explains the installed extension namespace.

| Workflow | What works today | Main constraint |
| --- | --- | --- |
| [Signed intensities](#1-signed-intensities) | Static display mapping in RAM and VDB | Quantitative values across frames and levels remain unverified |
| [Processed overlay](#2-processed-overlay) | Direct array imports and external processing | Crops and resampling need correct affines |
| [EM display](#3-em-display) | Opt-in scattering and constant alpha | Needs scene lighting |
| [Per-object measurements](#4-per-object-measurements) | Read evaluated attributes | Requires real object IDs and a sampling definition |
| [Tracks](#5-tracks) | Independent nodebpy group | Time and coordinate conversion |
| [Class layout](#6-class-layout) | Independent nodebpy group | ID lookup and instance origins |
| [Camera](#7-camera) | Evaluated surface and bpy | Threshold and sampling affect the estimate |
| [Map and structure](#8-map-and-structure) | Two separate loaders | Physical registration needs verification |
| [RGB](#9-rgb) | Three live grids mixed in one branch | Requires a common static display range |
| [Mesh prompts](#10-mesh-prompts) | Coordinate conversion is feasible | Defer inference and annotation integration |

### Reproduce the small checks

Run `python examples/intensity.py` from this directory with NumPy installed to check the signed mapping and RGB ratios. The Blender helpers define functions so importing them does not create a scene. For the two CSV groups pass absolute paths to the provided fixtures. Both groups are separate Blender data blocks. Connect them in a Geometry Nodes modifier or an existing tree. They do not modify a microscopy dataset on import.

## 1. Signed intensities

Use [diverging](examples/intensity.py) to measure the full finite array once. Set the physical input range independently of the two values that should receive the extreme colors. Keep the raw array for analysis.

```python
import numpy as np
from intensity import diverging, unit_display_range

raw = np.array([[-2., -1., 0.], [1., 3., 6.]])
limits = (float(raw.min()), float(raw.max()))
display, bounds, stops = diverging(raw, data_range=limits, color_range=(-1, 3))
ds = micn.add_image(display, colormap="coolwarm",
                    contrast_limits=[(x * .9999, y) for x, y in stops])
channel = next(iter(ds.volume.bundle.values()))
unit_display_range(channel)
```

Zero sits at 0.25 of the input range. The contrast stops are `[(0.125, 0), (0.25, 0.5), (0.625, 1)]`. The middle stop maps zero to the neutral color. Values beyond the outer stops saturate. Set opacity independently if zero should disappear.

**Static display range.** The [helper](examples/intensity.py) sets display bounds on the live import node after loading float data prepared in [0, 1]. Both storage paths divide by a peak before storing values. The helper compensates using the actual Original Maximum. It accepts peaks from 0.0001 through 1 because the VDB Maximum socket is capped at 10000. Normalized grids end at 0.9999. Multiply display stop positions by 0.9999 for exact alignment. Repeat the helper after a data reload, which refreshes the import metadata. This example assumes a single static full-resolution image. The [sampling tests](../../tests/test_shader_api.py) check evaluated grid values before rendering and color management.

**Quantitative measurements.** A color ramp cannot recover lost intensity information. The current [grid group](../../microscopynodes/nodes/geometry/utilities/import_microscopy_volume.py) remaps and clamps before multiplying by the original maximum on its unnormalized path. That operation can lose the signed offset. [RAM scaling](../../microscopynodes/io/volume.py) can depend on the sampled view. Define a fixed physical range per source, carry gain and offset through both backends, and verify background and sparse voxels separately. Check the same values across frames and levels. Avoid scanning a lazy dataset unless requested.

## 2. Processed overlay

[raw_and_smoothed](examples/intensity.py) applies [scikit-image Gaussian filtering](https://scikit-image.org/docs/stable/api/skimage.filters.html#skimage.filters.gaussian) with `preserve_range=True`. A 0.2 µm filter needs different voxel sigmas along Z and XY. The result is a CZYX array.

```python
from intensity import raw_and_smoothed
from sample import specimen

pair = raw_and_smoothed(specimen()[1])
ds = micn.add_image(pair, channel_axis=0, channel_names=["Raw", "Smoothed"],
                    scale=(0.4, 0.1, 0.1), colormap=["cyan", "magenta"])
```

For file input, use `micn.open`, or import two calibrated files as [one model](README.md#combine-files). For a cropped or resampled result, give it its own affine. Compare an aligned landmark in both channels. Keep scikit-image optional and outside the extension.

## 3. EM display

```python
from em import open_em
ds = open_em("tomogram.mrc", density=0.5)
```

[open_em](examples/em.py) uses the first channel, a black-to-white palette, scattering and the existing [Constant Alpha mode](../../microscopynodes/nodes/shader/volume_alpha.py). Constant density applies **inside** the alpha limits. The group clips the endpoints. Light the scene for scattering. Check that empty space stays clear and two in-range intensities differ in brightness at equal density.

The opt-in helper uses the same live branch as a GUI import. Ordinary file opens keep their defaults because a file extension alone cannot distinguish a tomogram from a probability map.

## 4. Per-object measurements

```python
import bpy
from evaluated import object_means

ds = micn.Dataset.from_holder(bpy.context.active_object)
means = object_means(ds.labelmask.object, ids="oid", signal="signal_mean")
```

This works on a prepared mesh. Start with the [projection recipe](examples/projection.py) for the live editor syntax. The current [projection group](../../microscopynodes/nodes/geometry/measure/project_grid_to_mesh.py) averages samples along each point normal. For labels, retain the [imported instance ID](../../microscopynodes/nodes/geometry/utilities/import_microscopy_meshes.py), realize instances and ensure `oid` and `signal_mean` reach the final mesh as integer and float point attributes. A plain isosurface needs a separate connected-component or label assignment. Restrict the input to one label source if IDs repeat.

[object_means](examples/evaluated.py) reads the [evaluated mesh](https://docs.blender.org/api/current/bpy.types.Object.html#bpy.types.Object.to_mesh), skips nonfinite samples and releases temporary geometry. It returns an unweighted vertex mean per ID. Remeshing can change that statistic. For an area mean, weight triangle means by world-space area. For voxel statistics, measure the original image with its label array. Record frame, level, units and any normalization. Check IDs 2 and 8 with expected means 1.5 and 5.5.

## 5. Tracks

[track_group](examples/tracks.py) takes a numeric [CSV fixture](examples/tracks.csv) following the [napari tracks column order](https://napari.org/stable/howtos/layers/tracks.html#tracks-data). Sort by track ID and time. Add a zero Z column for 2D tracks.

```python
from tracks import track_group
group = track_group("/absolute/path/to/tracks.csv", radius=0.05)
```

Use the group on a separate mesh object parented to the holder with identity local transform. Import CSV produces points. Delete points later than the group's **Time** input, set XYZ positions, group by integer track ID, sort by time and sweep a circle along each curve. One observation has no line segment. The fixture yields two segments at time 1 and four at time 2.

Drive Time from the holder's requested frame offset plus the source start frame if the CSV uses absolute times. A retimed dataset may disagree with Scene Time. For axis-aligned data, set XYZ spacing and the offset from voxel zero to holder-local space. For rotations or shear, pretransform the table with the full voxel-to-holder matrix and leave group spacing and offset at identity. Splits, merges and gap rules need explicit lineage data. Phase 4 should expose time and transforms for reuse without taking ownership of this group.

## 6. Class layout

```python
from classes import class_layout
group = class_layout("/absolute/path/to/classes.csv", spacing=10)
```

[class_layout](examples/classes.py) consumes label instances **before** realization. Use [numeric columns](https://docs.blender.org/manual/en/5.0/modeling/geometry_nodes/input/import/csv.html) like the [example table](examples/classes.csv). Class selects X, rank selects Y and layer selects Z. Precompute ranks in Python. Use one row per integer `oid` starting at zero so Sample Index can look up the correct row. For sparse IDs, remap both sides to dense keys first. Check that ID 4 moves to (10, 0, 10).

The group positions instance origins. Center each object's geometry around its own origin first if every label shares the image origin. Use a separate visualization branch so spatial measurements still see the registered geometry. The sample assumes one class per object and a stable ID scheme across frames.

## 7. Camera

```python
from evaluated import frame_volume

model = micn.DatasetModel.from_file("volume.tif", resolution=0, cache_option="TEMPORARY")
model.channels = model.channels[:1]
model.channels[0].viz.volume = model.channels[0].viz.surface = True
ds = micn.load(model)
camera = frame_volume(ds)
```

[frame_volume](examples/evaluated.py) frames the central 96% of the evaluated surface vertices along each world axis. It creates an orthographic camera looking down world Z and hides the dedicated surface object in the viewport and render. The volume stays available. This changes the scene camera and hides **all** channels on that surface object. Use a separate helper surface for shared datasets.

The estimate depends on threshold and tessellation. Check for an empty mesh, outliers and a rotated holder. Use a complete static level for the estimate to avoid aiming at only the currently visible streamed region. A mass centroid would require voxel weights.

## 8. Map and structure

```python
import microscopynodes as micn
import molecularnodes as mn

density = micn.open("probability.mrc", resolution=0)
structure = mn.Molecule.load("structure.cif")
```

These are independent imports. The [experimental MRC reader](../../microscopynodes/file_to_array/sources/mrc.py) reads axis order, spacing and origin in ångströms. Use a compatible [Molecular Nodes version with Molecule.load](https://bradyajohnston.github.io/MolecularNodes/api/reference/Molecule.html#load). Check both extensions in the same Blender environment.

Map structure coordinates and voxel centers into one physical frame, then apply scene scale and placement once. Account for structure centering, map origin, handedness and any prior fitting transform. Validate three non-collinear landmarks and a known distance. Loading both files does not perform fitting. For probabilities, preserve a fixed 0–1 scale before interpreting a threshold quantitatively.

## 9. RGB

```python
from intensity import linear_rgb
from rgb import shade_rgb

planes = linear_rgb(image_yxc, white=255, srgb=True)
ds = micn.add_image(planes, channel_axis=0, channel_names=["Red", "Green", "Blue"])
shade_rgb(*ds.volume.bundle.values())
```

[linear_rgb](examples/intensity.py) uses one declared white level across all components. Choose 65535 for full-range 16-bit input or the actual encoding limit. Use the [sRGB transfer function](https://www.w3.org/TR/css-color-4/#color-conversion-code) for encoded pixels. Set `srgb=False` for linear data. Avoid normalizing each channel by its observed peak. A linear (255, 64, 0) pixel must arrive as (1, 64/255, 0).

[rgb_group](examples/rgb.py) adds pure red, green and blue contributions using two Mix Color nodes with factor 1 and Add blending. Feed three aligned scalar attributes into the group in one material, connect its color to one shading branch and choose one opacity policy. Disable duplicate shader contributions while keeping the source grids available. Additive mixing here is equivalent to combining the components directly.

The live example uses the static display range above, compensates for the 0.9999 peak in the color path and uses the brightest component for alpha. It mutes the green and blue shader contributions while keeping their imports available. The tests sample black, peak red, dim green and an all-zero blue component from both storage paths. An ordinary image texture is simpler for a single flat RGB plane.

## 10. Mesh prompts

**Deferred, high difficulty.** A prototype should export prompts first. For one known frame and slice, transform each annotation vertex from its object to world space, then through the inverse holder transform and inverse voxel-to-holder affine. Intersect the annotation with the requested slice. Convert the result to foreground/background points or a box in full-resolution image XY coordinates.

The [original SAM predictor](https://github.com/facebookresearch/segment-anything/blob/main/segment_anything/predictor.py) accepts image-space prompts. Read the corresponding source plane externally. A displayed grid may be cropped, resampled, transformed or unavailable after reopening. Require explicit source access and record the prompt frame, resolution and coordinate convention. Run inference outside Blender's main thread, validate that the source and frame still match, then bring the mask back as registered labels.

Start with a synthetic landmark and a round trip through a rotated, anisotropic dataset. Decide how to handle slice propagation, stale results and undo before considering live inference. Keep model weights, dependencies and inference outside Microscopy Nodes.
