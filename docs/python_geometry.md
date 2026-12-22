# Geometry Nodes

The `with` block sets the active node tree for [nodebpy](https://bradyajohnston.github.io/nodebpy/). Use `.i` for inputs and `.o` for outputs. In this example `path` points to the original image and `processed` is a ZYX array aligned with it.

## Build a custom graph

Each `import_grid()` call creates an import node in the active tree. Retrying an interrupted import with the same name, path and channel can finish its unloaded node. A channel pairs a named bundle input with a shader branch. To feed several outputs from one import, keep its returned wrapper and connect `.o.grid` more than once.

```python
ds = micn.Dataset("Cells")
with ds.volume() as volume:
    dna = volume.import_grid(path, channel=0, name="DNA")
    filtered = volume.import_grid(processed, name="Filtered", scale=(0.4, 0.1, 0.1))
    volume.add_channel("Signal", grid=dna.o.grid)
    volume.add_channel("Filtered", grid=filtered.o.grid)
```

Files use reader calibration. Each import can use [dynamic or fixed resolution](python_data.md#mix-resolutions-in-one-tree). For arrays, `scale` and `translate` follow spatial array order (ZYX above). Alternatively, pass native XYZ `pixel_size` or a 4×4 XYZ `affine`. Both files and arrays accept zero-based `channel` and an optional `axes_order`. A configured `SourceModel` supplies its own channel and calibration. You can set the node name and choose whether to pin its reference level.

```python
source = micn.SourceModel.from_file(path, name="Signal")
ds = micn.Dataset("Overlay")
with ds.volume() as volume:
    imported = volume.import_grid(source)
    channel = volume.add_channel("Signal", grid=imported.o.grid)

print(ds.volume.sources["Signal"].path)
channel.shader.opacity = .7
with channel.shader.edit() as branch:
    branch.contrast_input = branch.intensity ** 2
```

The default shader uses the native color for the new channel’s position in the bundle. You can reuse a grid for several outputs and each gets its own color, even if you have rewired the material. The optional `shader=` argument sets appearance independently of the grid or mesh. Each access to `model.channels[0].viz.volume_shader` returns a new volume configuration with the colormap, contrast limits, opacity and emission. Use `model.channels[0].viz.mesh_shader` for a surface or label mask. It carries the colormap and emission. You can set its `attribute` to color a mesh by a projected signal. See the [projection example](python_examples.md#project-onto-a-surface).

The editor prepares new imports together on successful exit. Pending imports appear in the tree immediately. Wait for successful exit before updating them. To reconnect an existing input in the same tree, read `volume.sources["Signal"].o.grid`.

In scripts, `add_channel()` requires `grid=` for volumes or `mesh=` for surfaces and label masks. In Blender, **Add Empty Channel** creates a shader and a named bundle input that you can connect later in Geometry Nodes or with `replace_channel()`.

Use `replace_channel` to change geometry while retaining the channel’s identity and shader. Use `target.shader.apply(channel.shader.copy())` to copy managed settings between compatible branches. Each representation shares one material. Direct bpy edits are live, and a copied style is independent of later edits.

## Node groups and sockets

Use `mg = micn.nodes.geometry` for [geometry groups](api/geometry.md) and `ms = micn.nodes.shader` for [shader groups](api/shader.md).

- A constructor inserts a node into the active tree. Pass a compatible value or output socket. The signatures in the reference show accepted types and defaults. An ellipsis leaves a socket at its group default.
- Read inputs through `.i` and outputs through `.o`. For example, `split.o.inside_mask` and `split.o["Inside Mask"]` refer to the same socket. Grid inputs can report a float socket before a grid is connected.
- Use `.node` to access the Blender instance. Use `mg.MaskGrid.create_group()` to retrieve or build its definition without inserting a node.
- For a managed dataset, use `volume.import_grid(path, channel=0)` or pass an array or `SourceModel` inside `with ds.volume() as volume`. It handles source preparation, calibration and streaming. Calling `mg.ImportMicroscopyVolume()` directly creates an unbound node.
- Both microscopy import groups expose `.affine` on bound instances. Their **Affine** inputs store the first three matrix rows relative to the holder. For example, `.i.affine_xt.socket` is the X translation. The optional **Channel Affine Matrix** input composes an external transform with these values. See [calibration and node updates](python_objects.md#change-an-import-or-its-calibration).

## Mask an EM volume

The [Dino masks archive](https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr) includes the EM image as `Data`. Reading both grids from this archive gives them the same spacing and dimensions. **Mask Grid** splits the image into two outputs, each with its own shader.

[Download dino_masks.py](examples/remote/dino_masks.py){download}

```python
--8<-- "design/python_api/examples/remote/dino_masks.py"
```

Try changing `"Nucleus"` to `"Chromosomes"` or `"Nucleoli"` and rename the first output accordingly. To preview only the masked region, set `ds.volume.channels["Surroundings"].visible = False` after the block.

## Project a signal onto a surface

Start with a volume channel called `Signal` and a surface called `Nucleus`. Use `read_grid` to bring the volume’s processed output into the surface tree. The projection stores its result on the mesh as `signal_mean`. Give the shader the same attribute name.

```python
with ds.surface() as surface:
    signal = surface.read_grid(ds.volume.channels["Signal"])
    projected = micn.nodes.geometry.ProjectGridToMesh(
        grid=signal, mesh=surface.channels["Nucleus"].mesh, holder=ds.holder.object,
        distance=.5, samples=12, direction="Both", name="signal_mean",
    )
    surface.replace_channel(
        "Nucleus", mesh=projected.o.mesh,
        shader=micn.MeshShader(attribute="signal_mean", colormap="magma"),
    )
```

The [complete script](python_examples.md#project-onto-a-surface) also exposes distance and sample count in the modifier. See [mesh projection](tutorials/mesh_projection.md) for the sampling options.

## Expose a modifier control

The default volume, surface and label mask recipes connect **Group Input** to the import node’s **Include** socket. Open the channel’s panel in the Geometry Nodes modifier to toggle it. Surface channels also expose **Threshold**.

```python
channel = ds.volume.channels["DNA"]
include = channel.inputs["Include"]
include.value = False
include.keyframe_insert(frame=1)
include.value = True
include.keyframe_insert(frame=20)
```

Turning off **Include** disables every use of that import. RAM streaming follows the evaluated control. A surface importing the same data has its own switch and can still request the data. Use `channel.visible = False` to hide only the shader contribution.

For a custom graph, `import_grid()` leaves **Include** on the node. Expose it with `expose_input()` if you want a modifier control.

```python
from nodebpy import geometry as g

with ds.surface() as surface:
    raw = surface.import_grid(path, channel=0, name="Signal")
    mesher = g.GridToMesh(grid=raw.o.grid, threshold=.25)
    cells = surface.add_channel("Cells", mesh=mesher.o.mesh)
    cells.expose_input("Threshold", mesher.i.threshold, min_value=0., max_value=1.)
    cells.expose_input("Include", raw.i.include)

threshold = cells.inputs["Threshold"]
threshold.keyframe_insert(frame=1)
threshold.value = .6
threshold.keyframe_insert(frame=40)
```

`cells.inputs` reads Blender’s current panel and modifier values. Use `threshold.socket` for the interface socket and `threshold.modifier_input` for direct access to Blender's value and animation methods. Calling `expose_input` again with the same name and target reuses the control. It refuses to overwrite a different link, driver or animation.

`cells.remove_input("Include")` restores the current constant on the node. Removal refuses animated, driven or shared controls. After manually reordering or renaming bundle entries, call `surface.sort_channel_inputs()` to match their panels without recreating sockets. The default builders do this automatically.

The package ships inline type information via `py.typed`. See [complete scripts](python_examples.md) for nodebpy editing and [Python node groups](node_reference.md) for typed sockets.
