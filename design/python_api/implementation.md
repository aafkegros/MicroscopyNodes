# Python API and shared GUI builders

**Status** The seven implementation phases, [node migration](node_rewrite.md) and [RAM rewrite](ram_rewrite.md) are implemented. The [release checklist](#7-release-and-document) is separate. The [scripting guide](README.md), [runnable examples](examples/) and [reference generator](../../docs_reference.py) describe the public interface. The [stubs](../../tests/typing/stubs/microscopynodes/) check that interface during development. The extension ships inline annotations.

**Planned follow-up** [Editable microscopy volume imports](import_node.md) covers the Python custom group, per-import storage and independent RAM budgets.

| Lookup | Result | Owner |
| --- | --- | --- |
| `model.channels[i]` | A `ChannelModel` pairing a source and visualization settings | Input model |
| `model.sources[name]` | The recipe’s editable `SourceModel` | Input model |
| `ds.objects[key]` | A volume or mesh wrapper, selected by modifier key | Blender holder |
| `obj.sources[label]` | One typed grid or mesh import, including imports without outputs | Geometry Nodes tree |
| `obj.channels[name]` | One `VolumeChannel` or `MeshChannel`, including derived outputs | Channel Bundle input |
| `obj.bundle_socket` | The complete bundle output for nodebpy | Geometry Nodes tree |
| `channel.shader` | A live branch of the object’s shared material | Material node tree |

The names in these mappings can differ. A single import can feed several outputs. An output that combines several grids can have no single `import_node`. A script can use `volume.sources["Raw"].o.grid` for the imported grid or `volume.channels["Masked"].grid` for the processed result in that tree.

## Shared architecture

```text
GUI panel → parse_blender_ui ───┐
Python factories → DatasetModel ┴→ build_request ─┐
Scripted recipes and raw imports → node_request ─┴→ prepare_data
                                                       ↓
                                                 apply_import
                                                       ↓
                                                Dataset._apply_batch
                                               ↙                      ↘
                                      default recipes           explicit targets
                                               ↘                      ↙
                                                geometry.bind_import
                                                       ↓
                                              attach RAM stream if used
```

The GUI and Python API use the same [Dataset](../../microscopynodes/blender_state/dataset.py) class. It wraps a Blender holder using databpy, finds managed children on demand and exposes `.exists` for each representation. Pydantic models describe import requests. Blender owns the resulting scene.

### Ownership rules for phase 4 and later

**Blender is the source of truth once an import has been applied.** A wrapper is a way to find and edit the actual Blender data. Closing an editor, dropping a Python variable or opening a second handle must leave the scene intact.

| Question | Read from | Lifetime |
| --- | --- | --- |
| What did the caller request? | Pydantic input, including lazy arrays, calibration and defaults | Import job or active editor |
| What exists now? | Holder children, modifiers, node groups, bundle sockets, links, material frames, drivers and keyframes | Blender scene |
| Which parts can Microscopy Nodes manage? | Existing holder properties and minimal identifiers on the managed nodes and sockets | Saved with those Blender data blocks |
| Which data can be read now? | File readers, cache artifacts and the active RAM stream | File or active session |
| What should a GUI action do? | Panel inputs and explicit update flags | One request |
| What gets cleaned up after an edit? | Temporary resources and import jobs. Blender keeps graph and material changes. | One edit context |

Do not serialize the model on the holder, maintain a Python registry of datasets, infer the original palette from a ramp or mirror the graph in Python. A copied style is an explicit user snapshot. User changes in Blender, bpy and nodebpy are equally authoritative. Leave unknown nodes and links alone. If a custom link controls a value that Python cannot evaluate, expose that link and report the limitation.

The holder stores creation defaults for storage and the cache directory. The [reload panel](../../microscopynodes/ui/gui_to_data_model.py) reads the common file, storage and scale from applied recipe imports. Independent scripted imports are excluded. [Saved scene behavior](public_api_cleanup.md#saved-scenes) covers mixed bindings and older graph interfaces.

Keep these three operations distinct.

- `micn.recipes.volume(obj, source)` creates a wired, editable channel in an active graph. Surface and labelmask recipes work in the same graph.
- `volume.import_grid(source)` binds a source in one active tree. Where preparation needs missing input data, require an explicit source. Never reconstruct a dataset model from an attached holder.
- `volume.add_channel(name, grid=...)` adds an existing socket to the bundle, including derived results on attached holders. This needs only Blender resources. The same applies to reading or replacing a bundle entry.

Use the [ten workflow examples](workflows.md) as design checks. Keep domain algorithms and independent graphs in NumPy, external libraries, nodebpy or bpy. Add a Microscopy Nodes hook only where a script needs knowledge of a managed object, transform, sample range, time or binding.

| Internal hook | Responsibility | Callers |
| --- | --- | --- |
| `build_request` | Separate the data batch and display settings, capture the target and update flags. Validate without mutating the scene. | Python load, GUI load and reload |
| `node_request` | Stage a batch targeting the exact live nodes for binding. | Scripted edits and node updates |
| `prepare_data` | Resolve requested source artifacts, allow cached hits, start RAM preparation or file export, support finish and cancel. | Synchronous runner and modal operator |
| `apply_import` | Revalidate target, apply prepared data and settings, attach streams and commit reload metadata. Return the dataset. | Both runners |
| `_EditSession._commit_imports`, `bind_pending_imports` | Submit surviving import nodes in a single request on successful exit. | Scripted graph edits |
| `Dataset._apply_batch` | Place the batch, apply recipes or bind explicit nodes, and finish the stream and timeline update. | Both runners |
| `geometry.bind_import` | Write one prepared grid or label mesh to a specific Blender node and its managed affine. | Default recipes, reloads and scripted imports |
| `add_channel`, `replace_channel` | Edit the actual bundle links and shader branches. Resolve slots from connections. | Default recipes and edit contexts |

The GUI owns panel state, progress, redraw, error display, cancellation, selection and the reload pointer. Python raises exceptions and returns live handles without changing the panel's input file or active selection. Both paths use the same scene placement, cache, source and graph rules. No script should have to populate scene form fields or call a UI operator.

## Source and channel boundary

[Array conversion](../../microscopynodes/file_to_array/arrays.py) splits a NumPy or Dask array into lazy `SourceModel` instances. File readers return a `SourceLevel` for each resolution. The GUI and high-level constructors create `ChannelModel(source=..., viz=...)` recipes. The `DatasetModel.sources` mapping resolves those source objects on demand.

The GUI and convenience loaders choose the default visualizations. `build_request` keeps those settings on the Blender side and translates each recipe into a `SourceImport` requesting a grid, a label mesh, both or neither. Volume and surface share the same grid. A scripted `import_grid` requests only a grid and needs no visualization recipe.

`ImportBatch` groups these requests for one worker message or RAM read. It shares the storage policy and bounds calculation with the public model. Each source’s `products` mapping starts with empty constructors and metadata, then preparation fills the requested entries. The file worker can return those entries without replacing the original lazy arrays. The RAM reader plans requests from individual import nodes. Matching views can share a packed range within a holder. Different crops or normalization can require separate ranges for the same file and channel.

`apply_import` passes the batch and display settings separately to `Dataset._apply_batch`. Scripts call `add_channel()` with a grid or mesh. The public method and default recipes share `_add_channel()`, which keeps prepared shader defaults out of the scripting signature. The GUI’s Add Empty Channel operator calls the shared private `_add_channel()` helper directly to create an unlinked bundle input and its shader. Default recipes supply the prepared intensity range, histogram or label count and associate the import with the resulting Blender bundle socket. Scripts choose which sockets to add independently of source binding. The default color follows the new channel’s position in the bundle, including after shader rewiring.

### Channel controls

[Channel inputs](../../microscopynodes/blender_objects/channel_inputs.py) associate a bundle socket identifier with a Blender interface panel identifier on the bundle node. The panel contains the actual interface sockets. The live wrapper resolves values on the modifier by socket identifier. It stores no copies of socket names, values, links or animation. Default recipes use `expose_input` to connect Include to Group Input for every channel. Surfaces also expose Threshold. Scripted graphs opt in to each control. Existing flat threshold and Include inputs remain readable in older scenes.

`sort_channel_inputs()` matches the managed panels to bundle order and names in place. Include controls the underlying import instance. Threshold controls Grid to Mesh. The [targeted checks](../../tests/test_channel_inputs.py) cover scripted and default controls, RAM, animation, ordering and reopening saved files.

### Geometry and shader construction

The [geometry helpers](../../microscopynodes/nodes/geometry/builders.py) create import nodes, apply grid metadata and connect sockets to the channel bundle with `add_bundle_input()`. The default paths use a reroute so switching slice modes can change its incoming link without replacing downstream processing. Surfaces expose the threshold on the returned Grid to Mesh node through the same channel controls as scripts.

The [shader helpers](../../microscopynodes/nodes/shader/builders.py) use the public [volume_shader and mesh_shader functions](../../microscopynodes/nodes/shader/paths.py) to build the same shading paths available to scripts. Each result references nodebpy nodes in Blender. It holds no copy of their values. The public histogram helpers draw a display from bin counts and refresh it in place. Volume and surface branches use separate Add Shaders nodes. Each takes the first free input or grows by one while preserving connected inputs. The frame records the bundle socket identifier so moving a shader connection does not change the channel it belongs to. [Histogram refreshes](../../microscopynodes/nodes/shader/histogram.py) update the existing curve in place.

The internal helpers work with Blender trees, frames and nodebpy sockets. Default recipes select the paths and settings. The wrapper binds prepared data and connects the resulting channels. The [builder tests](../../tests/test_channel_builders.py) cover slicing, branch connections and histogram updates.

### One multichannel wrapper and default recipes

[MultiChannelObject](../../microscopynodes/blender_objects/multichannel.py) wraps a holder child selected by its existing modifier name. The dataset keeps three lazy default handles. Each resolves the current Blender object on access. A graph can contain both grids and meshes. The live bundle socket determines whether its wrapper is a `VolumeChannel` or a `MeshChannel`.

All multichannel objects share `min_keys.MULTICHANNEL`. The [live mapping](../../microscopynodes/blender_state/dataset.py) reads the dataset-local name from each child’s modifier, for example `[Microscopy Nodes Annotations]`. The same key may occur under different holders. Duplicate keys under one holder raise an error.

The local names `volume`, `surface` and `labelmask` select the default recipes for loaders and GUI updates. The lazy handles resolve those same names when used in scripts. `ds.multichannel("surface")` and `ds.surface()` yield the same wrapper. A modifier rename moves a graph to its new key and leaves the old slot available. A Blender object rename alone has no effect on a modifier key.

Slot reservation and placement include all managed objects. Each object has its own source lookup. The GUI’s single-file check considers bound default recipes only. Moving a recipe to a custom key keeps its explicit bundle association for data rebinding. The GUI leaves the custom object’s graph and styling alone. [Named object tests](../../tests/test_named_objects.py) cover shared RAM grids, reopening, placement and edits across trees.

The GUI, loaders and [scripted recipes](../../microscopynodes/recipes.py) use the [same channel builder](../../microscopynodes/blender_objects/recipes.py). The GUI and loaders also add a slicing control and associate the import with the output for panel reloads. The volume recipe supplies the histogram and intensity range. The surface recipe runs Grid to Mesh and exposes its threshold. The label recipe imports meshes and remaps object IDs for coloring. Include applies to the consumers wired to that import. A sibling import has its own Include and affine controls.

A scripted edit starts with the existing graph or an empty bundle. It can import a grid into any tree and choose the processing before adding an output. A mesh added by a script has no implicit threshold or object-ID mapping. Recipe reloads preserve independent scripted imports. The RAM reader shares compatible reads and packed ranges across those imports. The recipes read the import’s Blender bundle binding to identify their own paths. No recipe or source configuration is saved on the wrapper.

Use the default node names and existing socket bindings for GUI updates. A custom tree that removes those conventions can fall outside GUI support. Avoid adding a recipe registry or rebuilding a custom tree on reload. Masked file reload already evaluates the default volume bundle in the [GUI operation](../../microscopynodes/ui/gui_to_data_model.py) and restores the original output link.

## Implementation by phase

### 1. Capture current behavior and extract the import pipeline

The [pipeline](../../microscopynodes/blender_state/import_pipeline.py) separates preparing readable data from changing Blender. For a synchronous import, `run_import(build_request(model))` does both. The [modal operator](../../microscopynodes/ui/ops.py) calls `prepare_data(request, modal=True)`, polls the job and calls `apply_import(job)` once. Closing an abandoned job releases its worker or staged RAM read. [Pipeline tests](../../tests/test_import_pipeline.py) cover GUI parity, failed exports, cancellation, target deletion, offline settings updates and reuse of the first frame.

### 2. Ship the first shared file workflow

[File options](../../microscopynodes/file_to_array/options.py) supply reader metadata, resolution selection and cache paths to the panel and `DatasetModel.from_file`. `micn.open(path)` is the synchronous shortcut for building and loading a file model. Inspect and edit a model before `micn.load(model)` when the defaults need changing. [File tests](../../tests/test_file_api.py) exercise scene placement, cache options and validation.

### 3. Wrap Blender objects and distinguish sources from outputs

`Dataset.from_holder(holder)` attaches without reading pixels or recreating a model. Each object resolves [typed imports](../../microscopynodes/blender_state/sources.py) by label, falling back to node name and disambiguating duplicates locally. The [channel wrapper](../../microscopynodes/blender_objects/channels.py) reads the live bundle input and material link. It resolves explicit recipe bindings first, then direct import links through reroutes. Following arbitrary processing nodes would be ambiguous. [Holder tests](../../tests/test_dataset_state.py) and [named object tests](../../tests/test_named_objects.py) cover multiple handles, offline files and edited graphs.

### 4. Live geometry editing and default recipes

Each [editing session](../../microscopynodes/blender_objects/editing.py) activates the existing nodebpy tree and queues new imports until successful exit. `Dataset()` creates the holder and placeholder helpers. The first import establishes placement. Channel links and shader edits are immediate. Exceptions leave those Blender changes visible and close temporary jobs. A retry can finish an interrupted node. `read_grid(channel)` uses Object Info in relative space and Get Named Grid for a processed grid from another object. [Geometry tests](../../tests/test_geometry_api.py) cover retries, derived grids, cycle checks and reopening a scene.

### 5. Support arrays, independent sources and streaming

[Array conversion](../../microscopynodes/file_to_array/arrays.py) and [image adapters](../../microscopynodes/api/adapters.py) share native XYZ calibration. NumPy inputs become lazy Dask arrays. Existing Dask chunks are preserved. Anonymous data stays in process and requires a live session or persistent export. Labels use mesh files. The [array tests](../../tests/test_array_api.py) cover calibration, storage and mixed-source workflows.

Each included RAM import requests a view, even when disconnected. The reader uses evaluated Include controls when available and keeps computed links resident. Compatible requests share work independently of graph slots. A missing viewport allows an uncropped view within budget. See the [RAM plan](ram_rewrite.md) for request validation, cancellation, packing and delivery.

### 6. Share shader editing and finish GUI reload integration

[Live branches](../../microscopynodes/blender_objects/styles.py) resolve shader slots through Add Shaders. `copy()` returns detached settings. `apply()` writes configured controls. A [shader edit](../../microscopynodes/blender_objects/shader_edit.py) stages nodebpy links until successful exit. Update Data alone preserves styling. Update Settings reapplies managed panel values, including unchanged values that replace manual ramp edits. [Shader tests](../../tests/test_shader_api.py) cover style copies, custom links and reloads. [Intensity workflows](workflows.md) describe the limits of quantitative interpretation.

### 7. Release and document

The [GUI guide](../../docs/python_api.md), [examples](examples/), [public contract tests](../../tests/test_public_api.py) and [installed extension check](../../tests/check_installed.py) are available. For a release, verify both import namespaces, run the full suite in the pinned environment when authorized, execute the examples against the installed extension without stubs, check interactive cancel/retry and undo/redo, and render the masking and projection examples in the background. Publication is a separate decision.

## Appending to an existing holder

Use `with Dataset.from_holder(holder).multichannel(name) as obj:` and call `micn.recipes.volume`, `surface` or `labelmask` inside the block. Each call returns a live channel. Its `import_node` exposes the path, file channel and calibration. The session binds all new imports together on exit, reading placement and storage from Blender. File-backed appends can proceed with offline older sources. RAM appends reuse live deliveries or recover bindings from the holder and its import nodes.

## Next steps after the initial implementation

A, B and C are implemented. The proposed GUI node, optional performance work and broader custom graph support are separate.

### A. Share the binding operation

The [editor](../../microscopynodes/blender_objects/editing.py) creates nodes immediately so a script can wire their outputs. On successful exit it submits only surviving queued nodes to [the import pipeline](../../microscopynodes/blender_state/import_pipeline.py). Fan-out from a bound node’s output needs no new import. Edits without pending data still refresh live RAM inclusion.

All entry points use the same import slot allocation rule. Shader positions are independent of import slots. Appends and edits check the holder's units and read its storage settings from Blender. Explicit nodes stay on the main-thread request, separate from the serializable data batch. The RAM reader checks their Include controls during staging. Before application, the pipeline verifies the holder, live node, graph key and applied binding UUID. A copied node with the same name or ID cannot take over a queued binding.

[Dataset._apply_batch](../../microscopynodes/blender_state/dataset.py) handles placement, packed data, stream attachment and timeline changes once per batch. Only the default path runs visualization recipes. Both paths use [geometry.bind_import](../../microscopynodes/nodes/geometry/builders.py) to write the prepared product to the actual node and its instance calibration. A settings-only request skips data reads. Closing a failed or cancelled job releases staged resources.

[Editor tests](../../tests/test_geometry_api.py) cover exact node targeting, independent imports and interrupted jobs. [Array tests](../../tests/test_array_api.py) compare bounds and timing for default and scripted appends. [Holder tests](../../tests/test_dataset_state.py) cover offline file-backed siblings. [Pipeline tests](../../tests/test_import_pipeline.py) cover GUI parity, shared products and modal cleanup.

### B. Update a single import node

This section describes the current implementation. The [RAM rewrite](ram_rewrite.md) now stores calibration on each import instance. Read `node.affine` for a detached absolute XYZ matrix. Use `node.update_affine(matrix)` to change only that instance. The wider GUI editor remains separate.

The [node update functions](../../microscopynodes/blender_state/node_updates.py) accept a live Blender node or the typed import returned by nodebpy. Both microscopy import groups expose the same operations as methods. These operations apply to a bound node, including an import with no bundle entry. A channel resolves `channel.import_node` to a typed nodebpy wrapper when the binding is unambiguous. Use `.node` for the existing Blender node. No wrapper or source snapshot is persisted. Scripts can pass a selected node directly for derived graphs.

- `node.update_source(model)` prepares the requested grid or label mesh through A. On success the selected node takes a fresh binding UUID and keeps its helper names. Copies and sibling imports retain their own applied data. All downstream outputs see the change.
- Pass a file, NumPy or Dask array, or `SourceModel` as the replacement. To use the same grid twice in one tree, wire the existing import’s `.o.grid`. For a processed result from another tree use `read_grid(channel)`. A new `import_grid()` creates an independent instance.
- **Instance calibration.** `node.update_affine(affine)` validates the absolute XYZ transform in dataset units and changes only that import. Convert through the existing holder origin, keeping its bounds fixed. Replan RAM visibility and reuse resident samples when possible.
- The [targeted checks](../../tests/test_node_updates.py) cover node-local calibration, independent replacement, labels, animated values, failed preparation, culling, independently calibrated copies of one file and saved graphs with offline data.

#### Future GUI import node (outside this refactor)

Expose most user-facing `SourceModel` settings on an import node, including source location, channel, resolution and spatial calibration where applicable. Read the editable values from Blender and validate them as a source request when applied. Keep the existing binding active while the user edits. Avoid a persistent Python copy of the model.

Both right-click actions should call the same node-targeted `update_source` path as scripts.

- **Apply Changed Settings** validates the edited fields and rebinds the selected node. Use the affine-only path when appropriate.
- **Restart RAM Reader** requests a fresh read of the applied binding even if the source settings are unchanged. Keep pending edits separate. If the reader serves the whole holder, preserve the other bindings, Include controls and current frame when restarting it. Report when the original data cannot be reopened.

Test a shared volume/surface source, a selected node inside a derived graph, a reader restart without settings changes and a failed apply that leaves the previous binding usable. Verify the same behavior from Python and the node menu without a full dataset reload.

### C. Invalidate stale channel handles

Implemented in [channel handles](../../microscopynodes/blender_objects/channels.py) and the [live `obj.channels` mapping](../../microscopynodes/blender_objects/multichannel.py). A default selector follows its current modifier key. A channel checks that key, the Blender object and node tree session IDs, the bundle node and the socket identifier on access. These checks use only temporary identity information on the Python handle. No new properties are stored in the scene.

The [replacement tests](../../tests/test_named_objects.py) cover missing and reused keys, replacing a node tree, saved shader and input handles, and deleting a socket. Renaming the object in the Outliner, renaming a bundle entry and rewiring its existing socket preserve the handle. Reacquire channels after changing the modifier key or replacing a graph.

### D. Lookup performance

Deferred. Both `obj.sources` and `obj.channels` resolve Blender data on access. Historical timings for the removed dataset-wide source mapping do not describe these per-object views. Keep renames, deletions and edits visible through already acquired mappings.

### E. Keep custom graph recovery limited

Lower priority as workflows move toward focused changes. Document the managed nodes and sockets needed for each operation. Preserve user links, material edits and layout. If a custom graph no longer exposes the required structure, skip unsupported GUI work and give scripts a specific error. Avoid general graph repair or reconstructing a model for a full reload.

### RAM rewrite

The [RAM implementation](ram_rewrite.md) covers all seven steps. Each import owns its affine and contributes its own request. The loader coordinates compatible physical reads, dense results and holder-local packed ranges. [Baseline comparisons](ram_baseline.md) describe the measured read and packing behavior.

### Future workflows outside the initial refactor

- **Scientific data access is the highest priority here.** Explore `source.read(...)` or `source.to_model()` on an imported source. Distinguish original calibrated data, a selected resolution, a cropped RAM sample and a processed Blender grid. Specify time, region, units, lazy access and errors for missing files or lost anonymous arrays. Never silently substitute rendered or normalized samples for original measurements.
- **Dataset discovery.** Explore `Dataset.from_active()` and a scene-backed `micn.datasets` view. Define selection of a holder versus a child, scene filtering and ambiguous names before adding shortcuts.
- **Evaluated geometry and measurements.** Prototype mean projected intensity per object with a surface channel, evaluated mesh attributes and stable object IDs. Use bpy, databpy, nodebpy and NumPy where possible. Add a microscopy-specific helper only for semantics those libraries cannot supply.

## Scope and rollout

Keep the existing panel layout and operator IDs. Add only the source identification and reload safeguards required for mixed datasets. A visual graph editor, napari dependency and new cache format are outside this migration. Keep the original loader compatibility entry points as thin delegates while tests or external callers still use them. A release is ready when the same model yields equivalent Blender data from either entry point and editing through one preserves work done through the other.
