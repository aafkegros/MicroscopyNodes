# Python node groups

Use the same nodebpy classes as the Microscopy Nodes menus and default dataset builders. In a source checkout, import the groups like this.

```python
from microscopynodes.nodes import geometry as mg, shader as ms
from nodebpy import TreeBuilder

with TreeBuilder.shader("Channel shading") as tree:
    intensity = tree.inputs.float("Intensity", 0.5)
    alpha = ms.VolumeAlpha(value=intensity)
    shading = ms.MicroscopyShading(
        alpha=alpha.o.alpha,
        alpha_intensity_coupling=alpha.o.alpha_intensity_coupling,
    )
    shading.o.shader >> tree.outputs.shader("Shader")
```

In Blender's extension system, use the installed package path, for example
`from bl_ext.user_default.microscopynodes.nodes import geometry as mg, shader as ms`.

## Reading the signatures

- A constructor inserts a node into the active tree. Pass a compatible value or output socket. The signatures below show accepted types and defaults. An ellipsis leaves a socket at its group default.
- Read inputs through `.i` and outputs through `.o`. For example, `split.o.inside_mask` and `split.o["Inside Mask"]` refer to the same socket. Grid inputs can report a float socket before a grid is connected.
- Use `.node` to access the Blender instance. Use `mg.MaskGrid.create_group()` to retrieve or build its definition without inserting a node. Variants take the same key as their constructors, for example `ms.AddShaders.create_group(4)`.
- For a managed dataset, use `volume.import_grid(path, channel=0)` or pass an array or `SourceModel` inside `with ds.volume() as volume`. It handles source preparation, calibration and streaming. Calling `mg.ImportMicroscopyVolume()` directly creates an unbound node.
- Both microscopy import groups expose `.affine` on bound instances. Their **Affine** inputs store the first three matrix rows relative to the holder. For example, `.i.affine_xt.socket` is the X translation. The optional **Channel Affine Matrix** input composes an external transform with these values. See [calibration and shared updates](python_api.md#change-an-import-or-its-calibration).

## Geometry

{{ node_reference("geometry") }}

## Shader

Use [shader functions](python_api.md#build-a-shader-from-sockets) to build a path from several nodes. The returned `VolumeShaderNodes` or `MeshShaderNodes` exposes the individual nodes and a `.shader` output. Connect it to a material output or assign it inside a channel edit.

{{ node_reference("shader") }}
