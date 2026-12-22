# Objects, sources and channels

## From the GUI to Python

The panel and Python API share the file readers, data preparation, scene builders and shader controls. The snippets below assume you have already imported `micn`.

| In Blender | In Python |
| --- | --- |
| Select a file and inspect the channels | `model = micn.DatasetModel.from_file(path)` |
| Select a representation | `model.channels[0].viz.surface = True` |
| Import with those settings | `ds = micn.load(model)` |
| Open a file with defaults | `ds = micn.open(path)` |
| Select a fixed resolution in RAM | `micn.open(path, cache_option="IN_RAM", resolution=0)` |
| Stream different resolutions | `micn.open(path, cache_option="IN_RAM", resolution="dynamic")` |
| Export files to a folder | `micn.open(path, cache_option="PATH", cache_path=folder)` |
| List the volume’s visualization channels | `list(ds.volume.channels)` |
| Hide a shader contribution while retaining its grid | `ds.volume.channels["Signal"].visible = False` |
| Edit its contrast ramp | `ds.volume.channels["Signal"].shader.contrast_limits = (.1, .9)` |
| Open the underlying material tree | `ds.volume.material.node_tree` |
| Update Data only | `ds.update(model, update_data=True, update_settings=False)` |
| Update Settings only | `ds.update(model, update_data=False, update_settings=True)` |

**Update Data** refreshes source bindings and preserves styling. **Update Settings** reapplies the requested managed controls even when the panel values have not changed. A manual palette edit can therefore be overwritten. Custom shader links and derived outputs stay in the graph.

### Work on a GUI import

Select the dataset holder in the Outliner. With `micn` imported, use the following lines to change the first volume’s palette.

```python
import bpy

ds = micn.Dataset.from_holder(bpy.context.active_object)
if ds.volume.exists and ds.volume.channels:
    first = next(iter(ds.volume.channels.values()))
    first.shader.colormap = "inferno"
    print(first.name, first.shader.slot, first.shader.frame)
```

Blender owns placement, import nodes, channel names, links, material slots and keyframes. After reopening a project, attach again with `micn.Dataset.from_holder(holder)`. Each object’s `sources` mapping reads all managed import instances from its Geometry Nodes tree, including inputs without a bundle channel. The keys follow Blender node labels, falling back to node names. Duplicate labels get distinct lookup keys without renaming the nodes. Use `ds.volume.sources["DNA"]` or `ds.objects["EM"].sources["DNA"]` to select the exact instance. Inspect its `.path`, `.channel_index`, typed sockets and raw `.node`. Keep your input model separately for the original arrays and defaults.

Use `obj.sources` for import nodes and `obj.channels` for visualization channels. Both mappings follow Blender edits. Use `obj.bundle_socket` to wire all channels together in Geometry Nodes. A channel you take from it stays tied to its original object, graph and socket. You can rename the object in the Outliner, rename the channel or use `replace_channel()` to rewire it. If you change the modifier key, delete the socket or replace the graph, saved channel, shader and input handles raise `ReferenceError` on use. Look up the channel again at its current path, for example `ds.objects["Archive"].channels["DNA"]`.

### Import more channels

Use `ds.import_channel()` or `ds.import_channels()` to build the default representations for new sources. To connect a grid or mesh you already have, use [`volume.add_channel()` or `mesh.add_channel()`](python_geometry.md#build-a-custom-graph) inside the corresponding tree.

```python
reference = micn.SourceModel.from_file("reference.tif", name="Reference")
bound = ds.import_channel(reference, viz=micn.ChannelVizModel(surface=True))
ds.import_channels([
    micn.SourceModel.from_file("nuclei.tif", name="Nuclei"),
    micn.SourceModel.from_file("signal.tif", name="Signal"),
])
```

These calls work on empty, loaded and attached holders. Duplicate names become `Signal_001`, `Signal_002` and so on because Blender bundle keys use underscores.

Volume is enabled by default, so `surface=True` adds a surface alongside the volume. Both use the same prepared grid. For only a surface, use `micn.ChannelVizModel(volume=False, surface=True)`.

Each call returns a typed import node or a list of nodes in input order. For each channel the first enabled recipe wins in volume, surface, label mask order. Read `bound.node.label` for its Blender label. In the example, `bound` is the volume import. Its sibling is `ds.surface.sources["Reference"]`. Batch appends prepare the new sources together, keep existing custom paths and extend the holder’s spatial and time bounds. Existing file-backed sources can stay offline. For RAM datasets, reload any missing stream before appending. Anonymous arrays need a live Python session or a persistent export for future reads.

## Choose a volume, surface or label mask

`ds.volume`, `ds.surface` and `ds.labelmask` are all `micn.MultiChannelObject` handles. Accessing a handle is lazy. Opening an edit creates the object if needed and keeps existing nodes intact. The following pairs open the same tree and yield the same handle.

| Shortcut | Named editor |
| --- | --- |
| `ds.volume()` | `ds.volume("volume")` |
| `ds.surface()` | `ds.mesh("surface")` |
| `ds.labelmask()` | `ds.mesh("labelmask")` |

For example, `ds.surface.exists` checks the local key `surface` without creating anything. The GUI and convenience loaders apply the default recipes. Opening an empty editor leaves its bundle empty.

| Handle | Scripted channel input | GUI and loader defaults |
| --- | --- | --- |
| `ds.volume` | `grid=` and `VolumeShader` | Grid shading with an intensity range and histogram |
| `ds.surface` | `mesh=` and `MeshShader` | Grid to Mesh with an exposed threshold |
| `ds.labelmask` | `mesh=` and `MeshShader` | Imported label meshes colored by object ID |

In a script, you choose the path. For example, you can import a grid into either mesh tree and build your own mesh. Adding a custom mesh to the labelmask tree leaves its colors under your control. An existing label mesh has no grid to read.

For type annotations, use `micn.MultiChannelObject[micn.VolumeChannel]` for volumes or `micn.MultiChannelObject[micn.MeshChannel]` for either mesh tree.

## Multiple volumes and meshes

Call `ds.volume(name)` or `ds.mesh(name)` to edit an object by name. On first use Blender creates a new object with an empty bundle and its own material. The [complete example](python_examples.md#named-objects) builds two volumes and an annotation mesh in one dataset.

```python
from nodebpy import geometry as g

# Set path and em_path to the fluorescence and EM files.
ds = micn.Dataset("Overlay")
with ds.volume("Fluorescence") as fluorescence:
    dna = fluorescence.import_grid(path, name="DNA")
    signal = fluorescence.add_channel("Signal", grid=dna.o.grid)

with ds.volume("EM") as em:
    density = em.import_grid(em_path, name="Density")
    em.add_channel("Signal", grid=density.o.grid, shader=micn.VolumeShader(emission=False))

with ds.mesh("Annotations") as annotations:
    grid = annotations.read_grid(signal)
    annotations.add_channel("Outline", mesh=g.GridToMesh(grid=grid, threshold=.4).o.mesh)
```

`ds.objects` is a read-only mapping of managed volume and mesh objects under this holder. Its keys come from the Geometry Nodes modifier. For example, `[Microscopy Nodes EM]` gives the key `EM`. Read it through `em.local_name`. Two datasets can both have an `EM` even if Blender calls one object `EM.001`.

Renaming a Blender object leaves its key intact. Rename the modifier to `[Microscopy Nodes Detail]` to change the key to `Detail`. If you duplicate a child in Blender, give its modifier a unique key within the dataset. The mapping reports duplicate keys instead of choosing a sibling. Removing or reparenting a child updates the mapping immediately.

Use `with ds.objects["EM"].edit() as em:` to reopen a tree by its local name. A named editor rejects an existing object of the wrong type. Use `import_grid(path, channel=0)` in each tree for independent imports, or `read_grid(signal)` to read another volume’s processed output.

Named objects share dataset placement. Their graph, material and visibility are independent. Default GUI recipes still target the default objects. `Dataset.from_holder(holder)` discovers named objects from Blender after reopening a file.

## Reload a dataset

A full `ds.update(model)` refreshes the default recipes. It can disable omitted recipe channels. Independent inputs created with `import_grid()` keep their data, Include setting, calibration and custom graph. Use `ds.update(model, update_data=False)` for visualization changes alone, or `node.update_source(model.sources["Signal"])` to replace one input.

The GUI reload panel handles recipes from one file. Independent scripted inputs can use other files or arrays. When switching the holder from RAM to file storage, the loader exports its independent RAM grids too. Existing file-backed inputs keep their cache links. After reopening a saved project, a data reload can reopen scripted RAM files using their stored path, channel and resolution. A saved graph cannot recreate an anonymous Python array. Export it before closing Blender if you need it in a later session.

## Change an import or its calibration

After the editor closes, the typed import node has two update methods. The same calls work on the underlying Blender node through `micn.update_source(node, source)` and `micn.update_affine(node, affine)`. Read `channel.import_node` to get a typed nodebpy wrapper for the current import. Volume and default surface channels return `ImportMicroscopyVolume`. Label masks return `ImportMicroscopyMeshes`. A derived output without a single associated import returns `None`. Use `.i` and `.o` for typed sockets and `.node` for the underlying Blender node. Iterate `obj.sources.values()` for all typed import instances in one tree. To inspect every tree, iterate `ds.objects.values()` first.

See the [Python API reference](python_reference.md) for signatures, overloads and model fields.

```python
import numpy as np

ds = micn.Dataset("Registration")
with ds.volume() as volume:
    dna = volume.import_grid(path, name="DNA")
    volume.add_channel("Signal", grid=dna.o.grid)

# Retrieve the existing import through the channel, including after reopening a file.
dna = ds.volume.channels["Signal"].import_node
if dna is None:
    raise ValueError("Signal has no single associated import")
print(dna.node.name, dna.o.grid.socket.name)

# Read an independent copy in XYZ dataset units and shift X by two units.
calibration = dna.affine
calibration[0, 3] += 2.0
dna.update_affine(calibration)

# Only the volume import switches. Its existing output and shader stay wired.
replacement = dna.update_source(micn.SourceModel.from_file(other_path, name="Registered"))
dna.update_affine(np.diag([0.1, 0.1, 0.5, 1.0]))
```

Both forms of `update_source()` require a `SourceModel` as the replacement. To reuse a node in the same tree, connect its `.o.grid` to another output. For a processed grid in another tree, use `read_grid(channel)`. Source updates preserve channel names, shader edits, Include and downstream links. Every output connected to the selected node sees its new data. Use a matching spatial unit. The input must be available to prepare a new binding.

Each new volume or label mesh import stores its own transform in a collapsed **Affine** panel. The first three rows contain the linear XYZ transform and translation (the T column). Blender stores the translation relative to the holder origin to retain precision. Read `node.affine` for the absolute transform, including on an offline file-backed dataset. Changing this NumPy copy leaves the scene untouched until you apply it.

`update_affine()` takes an absolute, invertible 4×4 XYZ matrix from voxel coordinates into physical dataset coordinates. It updates **only the selected import node**. All outputs wired to that node follow its transform. A surface can move independently of a volume reading the same data. It keeps the holder origin and extent fixed. It works offline on a saved file-backed graph. Linked or animated matrix values must be edited in Blender. RAM culling can request different blocks after a move.

Opening an older project leaves external Combine Matrix nodes in place. A data reload migrates static managed matrices onto the import nodes and applies the supplied model calibration. Settings-only updates keep the existing transform. Linked, driven or animated values are protected against automatic replacement. If an append needs to shift the holder origin, resolve any conflicting controls in Blender first.

### What gets shared

- Each enabled model source requests one grid for volume and surface combined. A label mask uses a separate exported mesh product. Adding a source through `ds.import_channel()` reserves a new dataset slot even when a file and index repeat.
- Separate calls to `import_grid()` create separate bindings even for the same model, path or array. Repeated names receive suffixes such as `DNA_001`. They can share cached blocks and compatible packed samples. Use `read_grid(channel)` to consume another object’s processed output.
- RAM streaming evaluates Include, Scale Mode, placement and visibility per import, including dependencies on hidden objects. A custom matrix link that prevents culling requests the full extent for that instance within its budget. The reader divides RAM between active datasets and then distinct visible views. Matching requests with the same sampling and normalization count once, including separate imports in different trees of one holder. A volume can use a fixed resolution while a surface uses multiscale sampling.
- Imports in one holder can point to the same packed range when their layout and normalized samples match. A change to one view can split that range. The reader keeps the other view’s samples and updates its offset if needed.
- Reopenable inputs use one worker with a bounded cache of decoded blocks. Compatible requests can reuse a block across channels, frames and strides before normalization. The worker shares cached blocks across holders when it can identify the backing data and its revision. Other cache entries stay local to one opening. Anonymous arrays are sampled locally and can share work within a batch when they use the same array object. The budget governs streaming and does not limit Blender's total memory or the original array.
- File-backed storage reuses valid exported files and metadata for compatible requests. Blender reads the VDBs or label meshes. These imports do not reserve streaming buffers.
