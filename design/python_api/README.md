# Microscopy Nodes Python API

Blender owns the scene. The Python API wraps its objects and nodes. Read the [ownership rules](implementation.md#ownership-rules-for-phase-4-and-later) and [ten workflow examples](workflows.md) for supported calls and limits.

The [folder reorganization plan](folder_reorganization.md) maps current dependencies and sequences the internal moves before the Markdown reference.

The [typing and discoverability plan](typing_discoverability.md) follows the completed [public API simplification plan](public_api_cleanup.md).

The [import API cleanup plan](cleanup.md) covers node access, preparation and RAM lifecycle management.

The [node rewrite subplan](node_rewrite.md) describes how the GUI and Python builders share nodebpy classes.

The [reference generator](../../docs_reference.py) reads `__all__` from `microscopynodes` and its node namespaces with Griffe. MkDocs builds the index, navigation, class pages and socket tables in memory. Add a public symbol to its package exports and document it in the source. Keep worked examples in the [Python guide](../../docs/python_api.md).

Mkdocstrings renders signatures and docstrings. The [Griffe extension](../../docs_fields.py) supplies Pydantic field help and handles inherited Blender properties. Black wraps long signatures.

From the repository root, run `python -m pip install -r requirements-docs.txt` followed by `python -m mkdocs serve` to preview the site or `python -m mkdocs build --strict` to check it. The docs build runs without Blender.

[Runtime checks](../../tests/test_public_api.py) verify that type hints resolve inside Blender and model schemas remain readable.

The [RAM implementation](ram_rewrite.md) explains how independent imports can share reads, use different transforms and receive different crops.

## Run the examples in Blender

Enable the development extension, open **Scripting → Text Editor → Open**, choose a [script](examples/) and press **Alt P**. Each script includes its demo data or generates temporary inputs. You can paste the entire script into a new text block. Without a visible 3D Viewport, automatic RAM culling loads the full extent within budget and resumes when the viewport returns. Start each example in an empty scene to avoid overlapping objects. The [GUI guide](../../docs/python_api.md) maps panel actions to Python calls.

## File loading and live datasets

Run these calls on Blender’s main thread with Microscopy Nodes registered. The scripts default to `bl_ext.blender_org.microscopynodes` for installations from extensions.blender.org. For a local checkout switch to the commented import. For a ZIP installed in the default local repository, replace `blender_org` with `user_default`. Use `micn` for Microscopy Nodes, keep `mn` available for Molecular Nodes and leave Python’s built-in `min()` accessible.

Use `micn.open(path)` for the default visualization. To inspect or change the configuration before creating Blender objects, use the two-step form below.

```python
import bl_ext.blender_org.microscopynodes as micn

micn.Scene.current().import_scale = "MICROMETER_SCALE"
model = micn.DatasetModel.from_file("experiment.ome.zarr", resolution=0)
first = model.channels[0]
first.source.name = first.viz.name = "DNA"
first.viz.volume = True
first.viz.surface = True
ds = micn.load(model)

print(first.source.affine, ds.volume.sources["DNA"].path)
print(ds.volume.channels["DNA"].grid, ds.surface.channels["DNA"].mesh)
print(ds.volume.object, ds.volume.node_tree, ds.volume.material)
```

`DatasetModel.from_file` reads metadata and keeps lazy arrays. It uses the same file options and channel preferences as the GUI. `micn.load` applies the configuration and returns a live dataset. Use `volume.import_grid(path, channel=0, name="Reference")` for one input in an active graph. The public model types include `DatasetModel`, `SourceModel`, `ChannelModel`, `ChannelVizModel` and `SceneModel`.

Check `ds.labelmask.exists` before accessing its Blender resources. A missing object has empty `.sources` and `.channels` mappings. RAM supports volumes and surfaces. For label meshes, choose a file cache such as `cache_option="TEMPORARY"`. See [scene, resolution and storage](#scene-resolution-and-storage) for the other options.

### Attach to an existing dataset

```python
import bpy
import bl_ext.blender_org.microscopynodes as micn

# Select a microscopy holder in Blender first.
ds = micn.Dataset.from_holder(bpy.context.active_object)
for name, output in ds.volume.channels.items():
    print(name, output.import_node, output.identifier, output.shader_slot)
```

Each attachment reads Blender’s current children, bundle inputs and shader links. It works without the source file and leaves streaming alone. Reattach after opening another Blender file.

Use `obj.sources` for import nodes and `obj.channels` for visualization channels. Both mappings follow Blender edits. Use `obj.bundle_socket` to wire all channels together in Geometry Nodes. A channel you take from it stays tied to its original object, graph and socket. You can rename the object in the Outliner, rename the channel or use `replace_channel()` to rewire it. If you change the modifier key, delete the socket or replace the graph, saved channel, shader and input handles raise `ReferenceError` on use. Look up the channel again at its current path, for example `ds.objects["Archive"].channels["DNA"]`.

Each object exposes typed import nodes in `obj.sources`. The current node label selects a specific Blender instance, even when another tree shares its data. Read `source.path`, `source.channel_index` and `source.node.label` from that instance. A derived output can have no single source. Keep the input model yourself if you need the original arrays, calibration or visualization defaults.

```python
attached = micn.Dataset.from_holder(ds.holder.object)
with attached.multichannel("Overlay") as obj:
    signal = micn.recipes.volume(obj, "signal.tif", name="Signal")
    reference = micn.recipes.surface(obj, "reference.tif", name="Reference")
print(signal.import_node.channel_index)
```

Each recipe returns a live channel. The edit prepares all imports together on exit and applies data-dependent defaults. Imports inherit storage from the holder unless overridden. Label masks need file storage and use temporary files on a RAM holder. Existing file imports can stay offline. RAM appends recover readable bindings from Blender and retain saved samples for offline sources.

### Sources and default channels

Use `SourceModel.from_file` or `SourceModel.from_array` for explicit configuration. On the returned model, `.data` is a lazy array, `.ix` selects the original channel and `.affine` maps voxels into physical space. A `ChannelModel` pairs a source with a `ChannelVizModel` for default construction. Pass a configured source directly to a recipe, for example `micn.recipes.surface(obj, source, shader=viz.mesh_shader)`.

`model.sources` is a read-only mapping over the current `model.channels`. It reads each recipe’s `.source` by name, disambiguating duplicate keys with `_001`, `_002` and so on. Editing a source affects the next load. Changing a visualization label leaves the source key alone. The live `ds.volume.sources` mapping reads Blender instead.

### Combine files

```python
dna = micn.SourceModel.from_file("dna.tif", channel=0, name="DNA")
signal = micn.SourceModel.from_file("signal.tif", channel=0, name="Signal")
signal.affine[0][3] = 2.25
nuclei = micn.ChannelModel(source=dna, viz=micn.ChannelVizModel(surface=True))
model = micn.DatasetModel(channels=[nuclei, signal])
assert model.sources["DNA"] is dna
ds = micn.load(model)
```

Both files supply channel zero. Each recipe can create a volume import and a surface import. Each import has its own affine and Include control, even when both use the same underlying data. Shader slots follow the actual links into Add Shaders.

The reload panel manages recipes for one file. It leaves independent scripted inputs in place. Keep the Python model for multi-file imports. To reapply it to an existing holder, use `ds.update(model)` with the complete configuration.

Multi-file progress and RAM status display separate lines for each source.

### Reload settings

**Update data** refreshes source data and sampling. Leave **Update settings** off to keep manual material edits on existing channels. With **Update settings** on, Reload reapplies the panel values to managed controls, even when those values have stayed the same. For example, reapplying Viridis replaces manual changes to the corresponding color ramp. Custom geometry links and shader slot connections stay in place.

### Build a graph from a file

Import microscopy groups from [`microscopynodes.nodes.geometry`](../../microscopynodes/nodes/geometry/__init__.py). The same classes are available through `micn.nodes.geometry`. Use `micn.VolumeShader` and `micn.MeshShader` to configure channels.

```python
import bl_ext.blender_org.microscopynodes as micn
mg = micn.nodes.geometry

ds = micn.Dataset("Masked image")
with ds.volume() as volume:
    raw = volume.import_grid("image.tif", channel=0, name="Signal")
    split = mg.MaskGrid(grid=raw.o.grid, with_="Box",
                        object=ds.slicecube.object, holder=ds.holder.object)
    volume.add_channel("Inside", grid=split.o.inside_mask)
    volume.add_channel("Outside", grid=split.o.outside_mask)

ds.volume.channels["Outside"].visible = False
```

The editor creates its representation on entry. On successful exit it prepares the new grids and label meshes together and places the holder and helpers. For another output in this tree, reuse `ds.volume.sources["Signal"].o.grid`. Each new call to `import_grid()` creates a separate input, even for the same file or model. To read metadata for a multichannel file once, use `model = micn.DatasetModel.from_file(path)` and pass individual sources such as `model.sources["Signal"]` to `import_grid`. See [two independent files](examples/file_graph.py) for the empty-dataset form. The file inputs must use matching physical units.

**Two independent controls** govern what is drawn and what is read.

- `output.visible` mutes or unmutes the shader link for one managed output. Its geometry stays available.
- For a custom import with an unlinked socket, `raw.node.inputs["Include"].default_value` controls the entire import instance. `output.included` reads the corresponding control if the output has an associated import. It returns `None` for derived outputs without a binding or an arbitrary computed link. RAM follows actual import instances in the holder's trees. A disconnected but included duplicate still requests its own view. A computed link keeps the buffer resident for Geometry Nodes to evaluate.

Use `with ds.surface() as surface` and `surface.read_grid(ds.volume.channels["Inside"])` to read a named grid into another tree. Use `replace_channel` to change the incoming geometry without reallocating its shader. Use `obj.sources[name]` to access the existing import, including from `Dataset.from_holder`. Call `obj.sources[label].update_source(path, channel=1)` to replace one input. An array or `SourceModel` works too. Bare inputs retain the Blender label. Use `name=` to change it. Runtime channels expose `import_node`, while `ChannelModel.source` describes input data before loading.

### Channel controls

`channel.expose_input("Distance", projected.i.distance, min_value=0.)` creates a Geometry Nodes modifier input and connects it to the node. The [projection example](examples/projection.py) exposes distance and sample count alongside the existing surface threshold. Read or keyframe the modifier through `channel.inputs["Distance"]`. Use `channel.remove_input("Distance")` to return a constant to the node.

Default volume, surface and label mask channels expose `channel.inputs["Include"]` through Group Input. Scripted imports leave the socket on the node unless the script explicitly exposes it. A shader’s visibility remains independent of this setting.

### Build a shader group

The [shader namespace](../../microscopynodes/nodes/shader/__init__.py) exposes the same nodes used to build the default materials. This example creates a standalone shader group with a single output. It does not modify a dataset.

```python
import bl_ext.blender_org.microscopynodes as micn
ms = micn.nodes.shader
from nodebpy import TreeBuilder

with TreeBuilder.shader("Constant alpha example") as tree:
    alpha = ms.VolumeAlpha(value=0.5, alpha_mode="Constant Alpha")
    shading = ms.MicroscopyShading(
        alpha=alpha.o.alpha,
        alpha_intensity_coupling=alpha.o.alpha_intensity_coupling,
    )
    shading.o.shader >> tree.outputs.shader("Shader")
```

For multiple branches, use `ms.AddShaders(count=2, shaders=[a.o.shader, b.o.shader])`. The inputs are available by index, starting at `.i[0]`.

## Runtime scope

Array loading, file loading, geometry editing, live shader editing and style copies are implemented. The packaged extension includes inline typing. The design stubs provide a separate contract check.

See the [implementation plan](implementation.md) for the shared GUI and scripting hooks, migration sequence and acceptance tests.

## Start with the amount of control you need

```python
import bl_ext.blender_org.microscopynodes as micn

ds = micn.open("experiment.ome.zarr")
```

For a CZYX NumPy or Dask array, start with the adapter when you know the voxel spacing.

```python
ds = micn.add_image(
    data, channel_axis=0, channel_names=["Nucleus", "Signal"],
    scale=(0.4, 0.1, 0.1), unit="µm",
)
```

To select representations before creating any Blender objects, stop at the model.

```python
model = micn.DatasetModel.from_image(
    data, channel_axis=0, channel_names=["Nucleus", "Signal"],
    scale=(0.4, 0.1, 0.1), unit="µm",
)
model.channels[0].viz.surface = True
ds = micn.load(model)  # Nucleus now has both volume and surface outputs.
```

| Read in order | What to look for |
| --- | --- |
| [Quick start](examples/quickstart.py) | Defaults for files, images and integer labels |
| [Calibration](examples/calibrated.py) | The same model expressed with native XYZ and adapter ZYX inputs |
| [Scene and sampling](examples/scales.py) | Physical pixel size, scene units, streaming and file export |
| [Channel recipes](examples/channel_recipes.py) | A volume, isosurface and label mask in one object |
| [Edit imports](examples/edit_imports.py) | Reopen a holder, replace one import feeding two channels, change storage and append a surface |
| [Named objects](examples/named_objects.py) | Two independent volumes and a mesh reading a processed grid |
| [Independent sources](examples/multiple_sources.py) | Begin with an empty dataset and import a different source inside an edit |
| [Masking](examples/masking.py) | Two source imports and two independently styled derived channels |
| [Projection](examples/projection.py) | A named grid crossing into a surface tree, then a named mesh attribute crossing into shading |
| [Shading](examples/shading.py) | Edit controls, insert a node and replace a single shader output |
| [Shader paths](examples/shader_paths.py) | Build shaders from intensity sockets in a channel edit and a standalone material |
| [Animation](examples/animation.py) | Use bpy for an orthographic camera and holder keyframes |
| [Processed overlay](examples/processed.py) | Compare a noisy array with a NumPy or optional scikit-image filter |
| [File graph](examples/file_graph.py) | Mask two generated TIFFs or provide your own files |
| [Signed intensities](examples/intensity.py) | Set a neutral point on a diverging palette |
| [RGB](examples/rgb.py) | Combine aligned grids with a shared white level |
| [EM](examples/em.py) | Light a scattering volume with constant alpha |
| [Measurements](examples/evaluated.py) | Measure projected signal by mesh island and frame the volume |
| [Tracks](examples/tracks.py) | Play a time-dependent CSV curve mesh |
| [Class layout](examples/classes.py) | Position four instances by class and rank |

[Sample](examples/sample.py) is the smallest generated two-channel image. The other scripts include their own data so they can be run independently.

## One loading path

The [public calls](stubs/microscopynodes/__init__.pyi) pass all arguments to the corresponding [model factory](stubs/microscopynodes/models.pyi), then call `load(model)`. Each load creates a new dataset. There is no implicit active viewer or napari dependency.

| Shortcut | Factory | Native behavior |
| --- | --- | --- |
| `open` | `DatasetModel.from_file` | Use existing readers, metadata and GUI resolution selection. An explicit resolution selects the corresponding dataset option. |
| `add_image` | `DatasetModel.from_image` | Convert array arguments and call `from_array`, then apply visualization overrides. |
| `add_labels` | `DatasetModel.from_labels` | Same spatial conversion for integer data, with labelmask enabled and volume and surface disabled. |

Native `DatasetModel.from_array` and `SourceModel.from_array` share one calibration helper. 2D, 3D and 5D arrays default to YX, ZYX and TCZYX. Specify the full axis order for other layouts. Axes are case-insensitive. Supply **either** `pixel_size` **or** a 4×4 affine acting on voxel centers. Reject both together. Native spacing is always XYZ, even for ZYX data. A positive scalar is isotropic over the present spatial dimensions. Use an XY pair for 2D (Z spacing 1) or an XYZ triple for 3D. For example, `pixel_size=(0.1, 0.1, 0.4)` expands to `diag(0.1, 0.1, 0.4, 1)`. The adapter's equivalent is `scale=(0.4, 0.1, 0.1)` for a ZYX array. Default to identity and micrometers for uncalibrated arrays. Store the unit as meters per unit. Preserve the existing reader metadata for files. An anonymous array gets one session-local source identity shared across all its channels.

### Adapter rules

- Infer YX or ZYX from two or three remaining dimensions after removing the optional channel axis. Normalize negative channel indices. For example, shape `(17, 65, 65, 2)` with `channel_axis=-1` becomes `zyxc`. 5D arrays default to TCZYX. An explicit `channel_axis` places C among the remaining TZYX axes. For 4D time series specify `axes_order="tzyx"`. RGB is never inferred. Reject duplicate axes, rank mismatches and disagreement between explicit axes and channel index.
- Read spatial scale and translation in array order, skipping C and T. Map by axis name into the XYZ diagonal and translation column. Missing Z has scale 1 and translation 0. Validate vector lengths and positive spacing. For ZYX, `scale=(0.4, 0.1, 0.1)` and `translate=(1, 2, 3)` give XYZ spacing `(0.1, 0.1, 0.4)` and origin `(3, 2, 1)`.
- Share a single lazy array across channels. Wrap NumPy once with Dask and retain existing Dask chunks. Keep `source_axes_order` intact and remove C from each channel's view. Building a model must not compute the whole image.
- Apply native defaults once, then explicit arguments. Broadcast one palette, one opacity or one contrast specification. A sequence of palettes or strengths must match the channel count. A nonempty name list must also match. Retain the source label and use the existing name sanitation and disambiguation rules for bundle keys.
- Use named palettes or solid colors. Interpret contrast limits in the grid's shader input range, normally normalized to 0–1. Opacity is a strength factor from 0 to 100 relative to the default Volume Alpha multiplier, with 1 preserving the default. Omitted values retain native histogram and style defaults.

### Contrast curves

Use the same `contrast_limits` values on a channel model or a `VolumeShader` when adding a channel. The adapter accepts one shared curve or `micn.PerChannel([...])` in source order. The wrapper must contain exactly one specification per channel.

```python
linear = (0.1, 0.9)
curve = [(0.0, 0.0), (0.2, 0.55), (0.7, 0.85), (1.0, 1.0)]
ds = micn.add_image(data, channel_axis=0, contrast_limits=micn.PerChannel([linear, curve]))
```

A flat pair expands to stops `[(low, 0), (high, 1)]`. A list of pairs always describes one ramp, even with two channels. The first number is the input stop and the second is the LUT coordinate stored in the contrast ramp's Alpha output. Require at least two strictly increasing stop positions with stops and values in [0, 1]. Values may decrease. Use linear interpolation and preserve every point during copies and reloads. Leave the opacity ramp independent.

### Working with image and label arrays

```python
import numpy as np
import bl_ext.blender_org.microscopynodes as micn

image = np.random.default_rng(42).random((8, 32, 32), dtype=np.float32)
ds = micn.add_image(image, scale=(0.4, 0.1, 0.1), colormap="inferno")
labels = micn.add_labels((image > 0.9).astype("uint16"), scale=(0.4, 0.1, 0.1))
```

Images start in RAM at their supplied resolution. To allow coarser sampling under memory pressure, set `model.dynamic_scale = True` on a model from `DatasetModel.from_image` before calling `micn.load(model)`. To export a volume, set `model.cache_option = "PATH"` and `model.cache_path` to a directory, keeping the resolution static.

Label IDs must be nonnegative integers. Zero is background. `add_labels` accepts integer and boolean arrays, exports temporary meshes by default and rejects RAM storage. For persistent meshes, pass `cache_option="PATH", cache_path=directory`. A saved Blender scene cannot reopen an anonymous array from its session ID. Keep the original data for reloading or use a persistent cache for playback.

## Scene, resolution and storage

**Physical placement.** Set `micn.Scene.current().import_scale` before loading or change `ds.scene.import_scale` afterward. Both access the same Blender scene property. Changing it affects all holders. An explicit choice is preserved when the first holder is created.

The affine maps voxel centers to physical coordinates in the channel unit. The holder applies `unit_in_meters / scene.output_scale` and scene placement. For 0.4 µm spacing, `"MICROMETER_SCALE"` (µm → m) produces 0.4 Blender meters, `"MICROMETER_DECIMETER_SCALE"` produces 0.04 and `"METER_SCALE"` produces 0.0000004. Auto uses the first nonempty physical bounds to target an extent of at most 10 Blender meters when a preset permits it. Adding data later keeps the resolved scale unless auto is explicitly selected again.

**Sampling.** For files, pass `resolution` and `cache_option` together to `micn.open` or `DatasetModel.from_file`. Numeric options are zero-based indices into the existing reader and rescaling choices. OME-Zarr option 0 is the finest native level. Set `model.dynamic_scale` for native models. Array factories start static. The `dynamic_scale` flag on an empty dataset applies to default recipe imports. Dynamic sampling changes the voxel spacing of the displayed grid while preserving its physical registration.

| Storage | Resolution | Behavior |
| --- | --- | --- |
| `IN_RAM` | `"dynamic"` (file default) | Use option 0 as reference. Choose the finest visible native level within the channel budget, then stride the coarsest level by powers of two if needed. |
| `IN_RAM` | integer | Stream visible blocks at that fixed level. Report insufficient budget instead of silently lowering resolution. |
| `TEMPORARY` | integer or omitted | Generate VDB or mesh artifacts under the temporary directory. |
| `PATH` | integer or omitted | Generate artifacts below the supplied `cache_path`. |
| `WITH_PROJECT` | integer or omitted | Generate beside the saved .blend. Reject an unsaved project. |

File caches default to the last GUI option and require static resolution. Reject explicit dynamic sampling with file caching. A file source can stream in RAM, and an array can be exported to files. Source format and cache lifetime are separate choices. Matching volume and surface views can share one RAM allocation across both default recipes and scripted trees. A single-level RAM source can still be strided in dynamic mode. The dataset sets storage and the initial sampling policy for recipes. Each RAM import has its own Scale Mode and reference level. Use separate datasets for different simultaneous storage policies.

## Inline sources

Pass a file, an array or a configured `SourceModel` directly to `import_grid()`. Paths use `SourceModel.from_file` and preserve reader calibration. NumPy and Dask arrays use `SourceModel.from_array`. 2D, 3D and 5D arrays default to YX, ZYX and TCZYX. Specify `axes_order` for other layouts, such as `"czyx"` or `"tzyx"`. The channel index starts at zero.

For `import_grid` in RAM, omitted `resolution`, `None` and `"dynamic"` all enable dynamic sampling. An integer fixes the file level on just that node. Arrays can be fixed at level 0. Pin a configured source with `resolution=source.dataset_resolution`. File-backed imports use the source level by default and reject `"dynamic"`.

```python
with ds.volume() as volume:
    dna = volume.import_grid(path, channel=2)
    filtered = volume.import_grid(processed, name="Filtered", resolution=0, pixel_size=(0.1, 0.1, 0.4))
    volume.add_channel("DNA", grid=dna.o.grid)
    volume.add_channel("Filtered", grid=filtered.o.grid)
```

`ds.volume.sources` reads the default volume’s import nodes directly from Blender. Repeated names receive the first free suffix, such as `Signal_001`. Anonymous arrays stay in the Python session. RAM reads compute visible blocks in process, so expensive Dask operations can delay viewport updates. Reopening a saved scene requires the original array or an exported cache to recover those samples.

## Starting with no data

```python
with micn.Dataset().volume() as volume:
    ds = volume.dataset
    imported = volume.import_grid("second.ome.zarr", channel=1, name="GFP")
    volume.add_channel("GFP", grid=imported.o.grid)

print(ds.volume.sources["GFP"].path)
```

Each dataset has three lazy default handles and can have additional named objects. All use `micn.MultiChannelObject`. Use `with ds.multichannel("Fluorescence") as fluorescence:` or `with ds.multichannel("Annotations") as annotations:` to create or edit a named object. The live `ds.objects` mapping uses the name inside each child’s `[Microscopy Nodes …]` modifier. Object renames and automatic numeric suffixes leave these keys intact. `ds.surface()` and `ds.labelmask()` open the same handles as `ds.multichannel("surface")` and `ds.multichannel("labelmask")`. Calling an existing handle opens a temporary editing session and yields that same wrapper. The first edit creates the Blender object if needed. You can continue to access the object, material and channels after the block ends.

```python
ds = micn.Dataset("Overlay", cache_option="TEMPORARY")  # Supports label meshes too.
assert not ds.volume.exists
with ds.volume() as volume:
    assert volume is ds.volume
    # Import grids and add channels here.

volume.object.hide_render = True

with ds.surface() as surface:
    # Build a surface from a bound source or a grid from the volume bundle.
    assert surface is ds.surface

with ds.labelmask() as labels:
    assert labels is ds.labelmask
```

For a standalone geometry group, use `nodebpy.TreeBuilder.geometry("My group")` directly. An empty `Dataset()` supplies a holder and placeholder axes and slice cube. Bounds, automatic scale selection and streaming wait for the first import.

- `obj.import_grid(path, channel=0)`, `obj.import_grid(array)` and `obj.import_grid(model.sources[name])` create independent imports. Pending nodes appear immediately in `obj.sources`, including through a second attachment to the same holder.
- To use the same import for several channels, reuse its `.o.grid` socket. Pass `shader=model.channels[0].viz.volume_shader` or `shader=model.channels[0].viz.mesh_shader` to apply configured styling.
- Use matching physical units. Appending expands the bounds and timeline as needed and compensates existing placements for changes to the holder origin. Image registration is up to the caller.
- Blender keeps graph and material edits if the block raises. The editor restores selection and releases temporary import resources. Retry an unfinished import with the original input and name in a new edit. Wait for successful exit before calling `update_source()` or `update_affine()`.

## Geometry ownership

[Scene handles](stubs/microscopynodes/scene.pyi) expose the Blender object, node tree, bundle socket and material. The handles `ds.volume`, `ds.surface` and `ds.labelmask` are always available. Reading a handle, its `.exists` flag or its initially empty `.channels` creates no representation. Access to Blender resources such as `.object` before creation raises `RuntimeError`. Calling a handle returns the same context manager as `.edit()`. Creation happens on entry, so `with ds.volume() as volume` and `with ds.volume.edit() as volume` share one implementation. Each wrapper exposes its parent dataset through `.dataset`. Use `read_grid`, `add_channel` and `replace_channel` inside the block. All multichannel objects support `import_grid` for grid sources. A label mesh alone has no grid to reuse. Reopen the context for further graph changes.

| Handle | Meaning |
| --- | --- |
| `ds.volume.sources["Signal"]` | A typed import node selected by its label, also available on attached holders |
| `volume.import_grid(source).o.grid` | Transformed grid from Import Microscopy Volume, before slice masking |
| `volume.channels["Signal"].grid` | Socket currently feeding the named volume entry, after any processing |
| `volume.read_grid(other_channel)` | Local socket for a grid in another volume bundle |
| `ds.surface.channels["Nucleus"].mesh` | Geometry feeding the named surface entry |

**Import.** Each new `import_grid()` call creates an [Import Microscopy Volume](../../microscopynodes/nodes/geometry/utilities/import_microscopy_volume.py) instance. Its wrapper exposes `.node`, `.node_tree`, `.i` and `.o`. Both `raw.o.grid` and `raw.o["Grid"]` select its grid. The GUI and loaders also create label mesh imports for labelmask recipes. Multiple default representations can use one prepared data product.

**Add a channel.** Scripts connect a grid or mesh with `obj.add_channel()`. Default recipes use the same underlying builder after adding slicing and any mesh conversion. The builder names the bundle input and connects its shader to the shared material.

Scripts must supply `grid=` for volumes or `mesh=` for surfaces and label masks. Only the GUI’s **Add Empty Channel** operator creates a bundle input without a geometry link.

Derived outputs require no dummy source, cache or histogram. A custom output starts with 0–1 ramps and the native color for its zero-based position in the bundle. Free shader slots and source indices do not affect that color. Pass `shader=` to override those settings. For script-created outputs, direct links and reroutes to a managed import identify the source. A processing node such as a mask can have several inputs, so its output has no inferred source.

**Edit.** On add, append `_001`, `_002` and so on to resolve name collisions. Replacement requires an existing entry. Validate socket type and owning tree before changing links. Read another object's grid with Object Info and Get Named Grid in holder space. Reject dependency cycles. A replacement keeps the output identity, visibility, shader slot and custom links. A supplied style updates managed settings in place. Use `channel.visible` to hide a shader contribution while keeping its grid or mesh available.

**Source inclusion.** Use `channel.inputs["Include"].value = False` for default recipes or `imported.node.inputs["Include"].default_value = False` for an unlinked scripted import. Both exclude that instance for all its consumers. An eligible included import requests data even if its output is disconnected. A single import with multiple links makes one request. Separate imports can share reads and packed samples when their views and normalization agree. Disabling one leaves samples needed by other consumers in place. Existing modifier switches remain connected in older files.

## Shared materials and live branch editing

Use `model.channels[0].viz.volume_shader` for colormap, contrast stops, opacity and emission. Use `model.channels[0].viz.mesh_shader` for colormap and emission on surfaces and label masks. Each property creates a fresh configuration. Neither selects geometry or changes representation flags. In the [projection example](examples/projection.py), the surface can take its palette from a different channel once the mesh has a `signal_mean` attribute.

```python
style = model.channels[1].viz.mesh_shader
style.attribute = "signal_mean"
ds.surface.channels["Nucleus"].shader.apply(style)
```

Each channel exposes a live `.shader` handle. For example, copy the current settings to another branch, then adjust only that branch.

```python
nucleus = ds.volume.channels["Nucleus"].shader
signal = ds.volume.channels["Signal"].shader
signal.apply(nucleus.copy())
signal.colormap = "inferno"
signal.contrast_limits = [(0., 0.), (.25, .6), (1., 1.)]
signal.alpha_limits = (.05, .95)
signal.alpha_mode = "Constant Alpha"
signal.opacity = .8

with signal.edit() as branch:
    branch.contrast_input = branch.intensity ** 2
```

A copy reads the actual ramp stops, including manual edits. Applying a style changes only its specified settings. Use `signal.volume_alpha.inputs["Alpha Multiplier"]` for direct keyframing. Opacity 1 sets this multiplier to 10. The supported range is 0–100. Constant alpha still clips values at the limits. Linked inputs keep their links, so the socket default can differ from the evaluated value.

**GUI reloads** use the same branch controls. Update Data leaves styling alone. Update Settings reapplies panel colors and emission, even if the panel values are unchanged. Custom links, derived branches, keyframes and controls omitted by the panel remain in place. Add Empty Channel creates a disconnected bundle entry and matching shader. Connect it in Geometry Nodes or with `replace_channel`.

The [shader contract](stubs/microscopynodes/shader.pyi) separates detached settings (`VolumeShader`, `MeshShader`) from live branches. Each representation owns one material. Identify each managed output by representation and socket identifier. Find its frame and read its current Add Shaders slot from the links. Reuse existing source IDs for legacy default branches. Allocate new IDs independently of channel indices and mutable display names. Each combiner reuses its first free input and grows by one when full. `channel.shader_slot` is `None` when no managed branch is connected.

```text
Named grid → Attribute ┬→ contrast ramp → Color LUT ──┐
                       └→ alpha ramp → Volume Alpha ──┴→ Microscopy Shading
                                                         ↓
                                                  Add Shaders[slot]
```

- A branch exposes its actual bpy nodes for inspection and keyframing. Its `copy()` takes an independent snapshot of managed settings only.
- `branch.edit()` activates the existing material tree for nodebpy. New nodes belong to that branch's frame. Read `intensity` from the attribute and `color` and `alpha` from the current upstream links. Assigning `contrast_input`, `color` or `alpha` rewires the respective branch input. Preserve the existing alpha coupling unless explicitly rewired via bpy.
- A volume `output` assignment changes only that branch's Add Shaders input. For meshes, change the shader feeding the existing geometry filter. A projected float attribute drives a separate signal reader and LUT. The channel attribute continues to select which mesh receives the shader.
- Validate links before committing managed edits. On error restore managed links and remove newly staged nodes. Direct bpy mutations are outside that guarantee.

## Runtime integration path

The GUI and Python API share the import pipeline. Blender owns the resulting graph and animation.

1. **Configure.** The panel and model constructors supply the same recipe types. The GUI handles input, progress and cancellation. Python loads synchronously.
2. **Prepare.** `prepare_data` resolves file artifacts or stages a RAM stream. Anonymous arrays stay in process. Worker messages contain data requests and exclude Blender objects.
3. **Apply.** `apply_import` rechecks the target and invokes `Dataset._apply_batch` on Blender’s main thread. Default recipes and explicit node targets share placement, binding and stream attachment.
4. **Update.** A complete data reload can disable omitted recipes. A recipe association must resolve to a live bundle input. Independent imports are retained. For one input use `obj.sources[name].update_source(source_model)` or `.update_affine(matrix)`. A calibration-only change keeps the holder bounds fixed.
5. **Reopen.** `Dataset.from_holder(holder)` reads the saved Blender graph without reopening pixel data. A file-based RAM input needs an accessible file for a fresh read. Recreating a lost anonymous array requires the original data. Existing persistent file exports can still play back.

## Validation

Run these checks from this directory. The syntax and signature check uses Python 3.9+ and optionally checks the local nodebpy wheel. For type checking, use mypy, Pydantic 2 and the extension's pinned nodebpy. Include the repository root after the prototype stubs so the checker reads the native node declarations directly. Mypy targets Python 3.13. Missing third-party imports are treated as untyped. The intentional mistakes in [check_types.py](check_types.py) each require a specific diagnostic. If one disappears, the unused-ignore check fails. These static checks run outside Blender.

```sh
python3 check_contract.py
MYPYPATH=../.. python3 -m mypy --python-version 3.13 --follow-imports=silent --ignore-missing-imports \
    --warn-unused-ignores examples check_contract.py check_types.py
MYPYPATH=stubs:../.. python3 -m mypy --python-version 3.13 --follow-imports=silent --ignore-missing-imports \
    --warn-unused-ignores stubs examples check_contract.py check_types.py
```

Run Pyright against the package and then the design stubs with the same Python environment. Both configurations check `check_types.py` and the example scripts. They flag unused ignores so an invalid call that starts passing fails the check.

```sh
pyright --project pyright.json --pythonpath "$(command -v python3)"
pyright --project pyright-stubs.json --pythonpath "$(command -v python3)"
```

The scripts use the existing `bl_ext` type alias without a corresponding Python source module. Pyright checks their default NumPy path with `USE_SKIMAGE=False`. Only the examples use the [minimal Blender declarations](pyright_support/) for dynamic `bpy` and `mathutils` names and allow standalone nodebpy `>>` links. The [inference contracts](check_types.py) use the environment’s own dependency hints. See [the recorded limits](typing_discoverability.md#5-check-inference-with-pyright) for raw Blender types.

The [installed check](check_installed.py) runs the complete scripts with no sibling imports or design stubs, checks public exports and renders the masking and projection examples. In a disposable Blender profile with the extension enabled in `user_default`, run `blender --background --python-exit-code 1 --python check_installed.py` from this directory. The [targeted example tests](../../tests/test_api_examples.py) also check evaluated Blender geometry.

### Acceptance scenarios

| Scenario | Expected observation |
| --- | --- |
| Load the calibrated pair and the equivalent GUI setup | Same axes, source names, physical bounds, colors and shader settings. No scene objects before load. |
| Move C to the last axis, or supply explicit TCZYX | Same spatial transform and channel views. Ambiguous rank, mismatched scale and wrong palette count fail before creating objects. |
| Set one opacity, two palettes and omit contrast | Both receive the strength, each receives its palette and the source histogram supplies contrast. |
| Switch from native pixel size to the equivalent adapter scale | Equal affine and physical bounds. Changing scene scale updates both holders without changing source voxels. |
| Inspect a fresh handle, enter its context twice and use the explicit edit form | No object before entry. All edits share one object, graph and parent dataset. Sibling representations stay uncreated. |
| Start empty, then add two channel-zero files | No empty bounds evaluation. Distinct bindings and correct samples for each file in one holder. Earlier geometry stays registered. |
| Copy a four-stop curve and reload | All positions and values survive. A two-stop list remains one shared curve across two channels. |
| Vary the RAM limit and switch to file export | Dynamic changes level when needed, static holds the selected level, dynamic export fails validation. |
| Import one source twice, then fan out one grid | Two independent import nodes. The extra link creates no third import. Replacing one preserves both shader slots. |
| Project Signal onto Nucleus | Mesh carries signal_mean. Other meshes retain their own materials' contributions. Direct cross-tree links fail. |
| Copy a style, edit one branch and exceed initial slot capacity | Shared material, distinct slots, unchanged sibling links and keyframes. Duplicate names receive a free suffix. |
| Reload VDB or RAM data, then reopen a saved project | Custom paths survive and frame changes update all live imports. Existing saved graphs remain usable. Unavailable anonymous sources are reported. |
| Load integer labels and cancel a GUI export | Label import uses mesh artifacts. Cancellation leaves previous dataset and stream intact. |
