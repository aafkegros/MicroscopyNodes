# Node rewrite subplan

**Status — proposed.** This work supports phases 4 and 6 of the [Python API implementation plan](implementation.md). Keep the GUI usable after each change. Use the existing nodebpy dependency without modifying it.

## What a script should look like

Each microscopy group has one Python class. Scripts, the Blender Add menu and the default dataset builders all use that class. The public namespaces follow Blender's two node editors.

```python
import microscopynodes as micn
from microscopynodes.nodes import geometry as mg
from microscopynodes.nodes import shader as ms
from nodebpy import geometry as g

ds = micn.Dataset("Overlay")
with ds.volume() as volume:
    dna = volume.import_grid(micn.Source(path, channel=2, name="DNA"))
    signal = volume.import_grid(micn.Source(path, channel=1, name="Signal"))
    masked = mg.MaskGrid(
        grid=signal.o.grid, with_="Grid", mask=dna.o.grid, holder=ds.holder.object,
    )
    volume.add_channel("Nuclear signal", grid=masked.o.inside_mask)

with ds.surface() as surface:
    grid = surface.read_grid(volume.bundle["Nuclear signal"])
    mesh = g.GridToMesh(grid=grid, threshold=0.25)
    surface.add_channel("Nuclear surface", mesh=mesh.o.mesh)
```

The proposed imports also work as `micn.nodes.geometry.MaskGrid` and `micn.nodes.shader.MicroscopyShading`. Users can mix microscopy groups and ordinary nodebpy nodes in any compatible tree. A dataset is only needed for managed operations such as source registration, streaming and publishing channels.

## One class, three operations

| Intent | Example | Result |
| --- | --- | --- |
| Get or build the shared group definition | `mg.MaskGrid.create_group()` | A Blender node tree. No active editing context or group instance is required. |
| Insert a node into an active tree | `mg.MaskGrid(grid=signal.o.grid, mask=dna.o.grid, with_="Grid")` | A new group instance with nodebpy inputs, outputs and access to the underlying `.node`. |
| Wrap an existing instance | `volume.import_grid(source)` when the source is already bound | An `mg.ImportMultiscaleGrid` pointing to the existing Blender node. Its links and input values stay intact. |

Blender owns group definitions, instances, sockets, links, animation and material branches. Resolve these from the live tree. Do not introduce a Python registry of instances or a second copy of socket values.

The [representation editing session](../../microscopynodes/blender_objects/editing.py) owns pending imports. It registers a `SourceModel`, locates or creates its import node, and coordinates preparation and binding through the existing pipeline. The node class describes the group's interface and construction. Calling `mg.ImportMultiscaleGrid(...)` directly leaves holder, data, sampling and calibration bindings to the caller.

## Migration in four reviewable changes

### 1. Expose the native classes and type their sockets

Start with [MaskGrid](../../microscopynodes/min_nodes/geo_nodes/masking/nodeMaskGrid.py), [ProjectGridToMesh](../../microscopynodes/min_nodes/geo_nodes/measure/nodeProjectGridToMesh.py) and [ImportMicroscopyVolume](../../microscopynodes/min_nodes/geo_nodes/utilities/import_microscopy_volume.py). They already inherit from `CustomGeometryGroup`.

- Introduce `microscopynodes.nodes.geometry` and `microscopynodes.nodes.shader` as explicit public exports. Initially import classes from their existing files. Expose shader classes as they become available.
- Use `ImportMultiscaleGrid` as the Python class name to match the existing Blender label `Import Multiscale Grid`. Keep the Blender group name and socket interface unchanged.
- Put constructor arguments, defaults, documentation and typed inputs and outputs on the defining class. Keep nodebpy's runtime `SocketAccessor` implementation, including named and indexed lookup. Follow its generated classes by narrowing `.i` and `.o` under `TYPE_CHECKING`.
- Return the actual import group class from `import_grid()`. Remove the duplicate classes, manually constructed socket wrappers and output tuples in [geometry.py](../../microscopynodes/geometry.py) once callers have migrated.
- Update package exports, examples, [design stubs](stubs/microscopynodes/), [type checks](check_types.py) and [contract checks](check_contract.py) together. Distinguish the existing shader configuration types from the new shader node namespace.

For example, the output declarations on `MaskGrid` would look like this. The constructor and group builder are omitted here.

```python
from typing import TYPE_CHECKING
from nodebpy.builder import CustomGeometryGroup, FloatSocketGrid, SocketAccessor

class MaskGrid(CustomGeometryGroup):
    _name = "Mask Grid"

    class _Outputs(SocketAccessor):
        inside_mask: FloatSocketGrid
        outside_mask: FloatSocketGrid

    if TYPE_CHECKING:
        @property
        def o(self) -> _Outputs: ...
```

Check runtime types independently. Blender's inferred socket structure determines whether nodebpy returns a float, grid or list wrapper. A static annotation cannot correct a mismatched runtime socket.

#### Wrapping an existing Blender instance

The [pinned nodebpy wheel](../../microscopynodes/blender_manifest.toml) provides `BaseNode(node)` inside an active builder and an inherited private `_from_node(node)` that returns the specific subclass without running its constructor. Use the latter at one internal boundary for managed imports. Check the node kind and required interface before wrapping. Accept renamed instances and avoid calling `create_group()` merely to inspect a node.

If public wrapping becomes useful, expose a small local `from_node()` mixin shared by geometry and shader classes. Keep the private dependency in one place either way. Test it when updating nodebpy. A public wrapper API is an open decision.

### 2. Consolidate geometry group construction and GUI imports

The current [geometry library](../../microscopynodes/min_nodes/geo_nodes/) already contains 30 `CustomGeometryGroup` classes. Many have a separate build function and a second function that finds or creates the Blender tree.

- Move each group's construction into `_build_group(self, tree)` where practical. Retain helpers shared by multiple groups. Convert the remaining procedural groups, including Crosshatch, Grid Verts, Scale and Scale Box.
- Replace redundant lookups and `*_node_group()` calls with the class's public `create_group()`. Preserve any existing interface checks, layout settings and migration logic that go beyond lookup by name.
- Let the GUI and [default representation builders](../../microscopynodes/blender_objects/base.py) obtain the same definitions. Existing bpy code can assign `node.node_tree = mg.MaskGrid.create_group()` without entering a nodebpy context.
- Keep menu categories and ordering explicit. Store classes in each menu category, derive display names from the definitions and let the operator call the selected class's `create_group()`. Keep internal utility groups out of the menu unless intentionally exposed.

### 3. Convert the shader groups

Convert the [shader builders](../../microscopynodes/min_nodes/shader_nodes/) to `CustomShaderGroup` classes. Start with fixed interfaces such as Normalize Luminance and Volume Alpha. Preserve the existing Microscopy Shading interface check for Emission / Scattering. A builder can use `tree.tree` for existing bpy construction code during migration.

| Special case | Required behavior |
| --- | --- |
| Add Shaders | Keep separate definitions for different input counts. Preserve existing slot connections when capacity grows. |
| Element-wise Compare | Select the correct definition for each operation and reuse it across instances. |
| Saved materials | Preserve group names, socket identifiers, defaults, frame associations, linked inputs and keyframes. |

The pinned `create_group()` accepts no variant arguments and bypasses the instance constructor. Choose a small class-level variant factory or explicit subclasses for parameterized groups. Verify that direct construction and GUI lookup select the same definition for each variant.

Keep `micn.VolumeShader` and `micn.MeshShader` as channel configuration types. A class such as `ms.MicroscopyShading` represents one node. The [phase 6 shader API](implementation.md#6-share-shader-editing-and-finish-gui-reload-integration) owns channel branch lookup, style copies and editing in a shared material.

### 4. Move files and separate the UI

Keep physical moves in a separate change so the functional diffs remain reviewable. The public packages keep the same names throughout the move.

```text
microscopynodes/
├── nodes/
│   ├── __init__.py
│   ├── geometry/
│   │   ├── __init__.py
│   │   ├── annotation/
│   │   ├── combine_channels/
│   │   ├── masking/
│   │   ├── measure/
│   │   ├── process/
│   │   └── utilities/
│   └── shader/
│       ├── __init__.py
│       ├── microscopy_shading.py
│       └── volume_alpha.py
└── ui/
    └── node_menus/
```

Use snake_case module names without a redundant `node` prefix. Keep flat public imports through each package's `__init__.py`. Move menu classes and operators into the UI package, preserve Blender operator identifiers, and update registration, internal imports, documentation links and contract-check paths. Document each public group from its class signature, socket annotations and docstring.

## Targeted acceptance checks

| Scenario | Expected result |
| --- | --- |
| Create a definition twice, then insert two instances | Both instances share one definition and have independent inputs. Looking up the definition creates no instance. |
| Import the same source twice and wrap a renamed node | Same Blender node, unchanged node count, links, Include value and animation. An incompatible node raises a clear error. |
| Type-check and run masking and projection | The checker and runtime agree on `FloatSocketGrid` for imported and masked grids, and `GeometrySocket` for volume and projected mesh outputs. Indexed access still works. |
| Add a group through the GUI and through Python | Same definition, interface and defaults. Registration and menu ordering remain intact. |
| Mix file, RAM and derived channels | Import bindings, holder transforms and streaming follow the existing pipeline. Publishing derived channels requires no additional source. |
| Reopen a saved scene and reload data | Custom geometry paths, branch links, animation and manual shader edits survive data-only reload. Update Settings retains its existing behavior. |
| Exercise shader variants | Different capacities and operations remain distinct. Identical variants reuse their definitions. Editing one branch leaves the others intact. |

Use the [geometry integration tests](../../tests/test_geometry_api.py), [dataset tests](../../tests/test_dataset_state.py) and [import pipeline tests](../../tests/test_import_pipeline.py) as starting points. Add focused group and type checks with each migration. Run only the relevant tests unless a full suite is explicitly requested.
