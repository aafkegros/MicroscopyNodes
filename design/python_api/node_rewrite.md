# Node rewrite subplan

**Status — all four parts implemented.** This work supports phases 4 and 6 of the [Python API implementation plan](implementation.md). Keep the GUI usable after each change. Use the existing nodebpy dependency without modifying it.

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

The imports also work as `micn.nodes.geometry.MaskGrid` and `micn.nodes.shader.MicroscopyShading`. Users can mix microscopy groups and ordinary nodebpy nodes in any compatible tree. A dataset is only needed for managed operations such as source registration, streaming and adding channels.

## One class, three operations

| Intent | Example | Result |
| --- | --- | --- |
| Get or build the shared group definition | `mg.MaskGrid.create_group()` | A Blender node tree. No active editing context or group instance is required. |
| Insert a node into an active tree | `mg.MaskGrid(grid=signal.o.grid, mask=dna.o.grid, with_="Grid")` | A new group instance with nodebpy inputs, outputs and access to the underlying `.node`. |
| Wrap an existing instance | `volume.import_grid(source)` when the source is already bound | An `mg.ImportMicroscopyVolume` pointing to the existing Blender node. Its links and input values stay intact. |

Blender owns group definitions, instances, sockets, links, animation and material branches. Resolve these from the live tree. Do not introduce a Python registry of instances or a second copy of socket values.

The [representation editing session](../../microscopynodes/blender_objects/editing.py) owns pending imports. It registers a `SourceModel`, locates or creates its import node, and coordinates preparation and binding through the existing pipeline. The node class describes the group's interface and construction. Calling `mg.ImportMicroscopyVolume(...)` directly leaves holder, data, sampling and calibration bindings to the caller.

## Migration in four reviewable changes

### 1. Expose the native classes and type their sockets

The [geometry namespace](../../microscopynodes/nodes/geometry/__init__.py) exports 34 `CustomGeometryGroup` classes. The [shader namespace](../../microscopynodes/nodes/shader/__init__.py) exports nine `CustomShaderGroup` classes alongside typed construction functions and their result types. Only group classes participate in Blender group lookup.

- [MaskGrid](../../microscopynodes/nodes/geometry/masking/mask_grid.py), [ProjectGridToMesh](../../microscopynodes/nodes/geometry/measure/project_grid_to_mesh.py) and the other groups declare typed inputs and outputs on the class. Runtime access uses nodebpy's named and indexed lookup.
- `import_grid()` returns [ImportMicroscopyVolume](../../microscopynodes/nodes/geometry/utilities/import_microscopy_volume.py). The Blender group is named `Import Microscopy Volume` and retains its socket interface. The separate top-level wrappers and duplicate output stubs have been removed.
- [Type checks](check_types.py) use the native declarations. [Contract checks](check_contract.py) verify the exports and accessor declarations. [Blender tests](../../tests/test_node_api.py) check every exported group's sockets, group reuse and wrapping of existing imports.
- Blender reports an unconnected float grid input as a float socket and a connected one as a grid socket. Grid inputs allow both. Grid outputs such as `MaskGrid.o.inside_mask` expose the grid interface.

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

The [geometry library](../../microscopynodes/nodes/geometry/) uses nodebpy classes throughout, including Crosshatch, Grid Verts, Scale Grid and Scale Box. Each class defines its interface and builds its graph in `_build_group`.

- The Add menu stores classes in explicit category order. The operator uses `create_group()` to supply the definition for Blender's interactive placement tool. Internal utilities stay out of the menu.
- The [geometry builders](../../microscopynodes/nodes/geometry/builders.py) open a nodebpy context on the live tree. They instantiate groups directly, for example `mg.MaskMesh(mesh=source, with_="Box")`. When appending a branch, they disable layout and input splitting so existing paths stay in place.
- The holder modifier keeps its saved interface migration for animated Frame inputs. Packed and ordinary holders use separate internal definitions. A data reload can replace a legacy import definition on the existing node.

### 3. Convert the shader groups

The [shader groups](../../microscopynodes/nodes/shader/) use the same nodebpy construction pattern. The public [volume and mesh functions](../../microscopynodes/nodes/shader/paths.py) build from scalar sockets in an active nodebpy context. They return references to the nodes and an unconnected shader socket. The [channel builders](../../microscopynodes/nodes/shader/builders.py) use those functions and supply attribute lookup, label remapping, geometry filtering and managed layout. Node names, frame membership, channel slots and links are read from Blender.

| Special case | Required behavior |
| --- | --- |
| Add Shaders | Keep separate definitions for different input counts. Preserve existing slot connections when capacity grows. |
| Element-wise Compare | Select the correct definition for each operation and reuse it across instances. |
| Saved materials | Preserve group names, socket identifiers, defaults, frame associations, linked inputs and keyframes. |

The two parameterized classes accept the same variant key for insertion and definition lookup. For example, `ms.AddShaders(count=2, shaders=[a, b])` inserts an instance of `ms.AddShaders.create_group(2)`. Likewise `ms.ElementWiseCompare("GREATER_THAN")` selects the definition returned by `ms.ElementWiseCompare.create_group("GREATER_THAN")`.

When growing Add Shaders, the existing node receives the larger definition so its links survive. Incompatible legacy Microscopy Shading, Normalize Luminance and Volume Transparency definitions stay attached to existing users. New nodes reuse a compatible sibling or build one alongside the old group. Fresh definitions use nodebpy's simple layout.

Keep `micn.VolumeShader` and `micn.MeshShader` as channel configuration types. A class such as `ms.MicroscopyShading` represents one node. The [phase 6 shader API](implementation.md#6-share-shader-editing-and-finish-gui-reload-integration) owns channel branch lookup, style copies and editing in a shared material.

### 4. Move files and separate the UI

The public packages now contain their own definitions. Scripts can keep importing groups from `microscopynodes.nodes.geometry` and `microscopynodes.nodes.shader`.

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

The [node menus](../../microscopynodes/ui/node_menus/) own Blender registration, category ordering, LUT actions and interactive placement. The public node packages contain no UI classes. [Colormap helpers](../../microscopynodes/blender_objects/colormap.py) are shared by the material builders and LUT operators.

The [Python node reference](../../docs/node_reference.md) uses a [MkDocs macro](../../mkdocs_macros.py) to read group and function signatures, socket annotations, result fields and docstrings from the exported symbols. This works without importing Blender. To add a group, define it in a snake_case module, import it in the public package and add its name to `__all__`. Add it to the relevant menu category if it should be available from Blender's Add menu.

## Targeted acceptance checks

| Scenario | Expected result |
| --- | --- |
| Create a definition twice, then insert two instances | Both instances share one definition and have independent inputs. Looking up the definition creates no instance. |
| Import the same source twice and wrap a renamed node | Same Blender node, unchanged node count, links, Include value and animation. An incompatible node raises a clear error. |
| Type-check and run masking and projection | The checker and runtime agree on `FloatSocketGrid` for imported and masked grids, and `GeometrySocket` for volume and projected mesh outputs. Indexed access still works. |
| Add a group through the GUI and through Python | Same definition, interface and defaults. Registration and menu ordering remain intact. |
| Mix file, RAM and derived channels | Import bindings, holder transforms and streaming follow the existing pipeline. Adding derived channels requires no additional source. |
| Reopen a saved scene and reload data | Custom geometry paths, branch links, animation and manual shader edits survive data-only reload. Update Settings retains its existing behavior. |
| Exercise shader variants | Different capacities and operations remain distinct. Identical variants reuse their definitions. Editing one branch leaves the others intact. |

Use the [geometry integration tests](../../tests/test_geometry_api.py), [dataset tests](../../tests/test_dataset_state.py) and [import pipeline tests](../../tests/test_import_pipeline.py) as starting points. Add focused group and type checks with each migration. Run only the relevant tests unless a full suite is explicitly requested.
