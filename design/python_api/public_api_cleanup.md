# Public API simplification

Follow-up to the [import and RAM cleanup](cleanup.md). Blender owns objects, graph links, applied import settings, calibration, bundle entries and materials. Models describe requested work. Readers, requests and editing sessions can disappear without changing what the saved scene means.

All seven passes are implemented. The checks below cover each pass independently.

## 1. Remove redundant entry points and dead code

Implemented.

Use `ds.multichannel(name)` for every named graph. Keep `ds.volume()`, `ds.surface()` and `ds.labelmask()` as lazy shortcuts for the default names. Calling an existing handle edits that graph, as does `obj.edit()`. A graph may contain both meshes and volumes.

Use `obj.sources[label]` or `channel.import_node` to access a typed import. Keep `update_source()` and `update_affine()` on those wrappers. Remove the package-level equivalents, the named overloads on handles, `Dataset.mesh()` and unused helpers for axes, URI joining, stream detachment and batch cache checks. Migrate call sites, stubs and reference checks in the same pass. Keep `channel.shader_slot` for outputs with no managed shader.

**Check** that named graphs, default handles, mixed channels, label meshes, saved files and node updates work. Check public exports and both sets of type hints.

## 2. Share creation and replacement inputs

Implemented. `import_grid()` creates a node in an active object edit. `update_source()` targets a bound node, including one obtained from a reopened scene. Both accept the same source forms through `api.adapters.source_model()` and share the import preparation pipeline.

```python
with ds.multichannel("Signals") as obj:
    raw = obj.import_grid(path, channel=2, name="DNA")
    obj.add_channel("Signal", grid=raw.o.grid)

raw.update_source(other_path, channel=1)
raw.update_source(processed, axes_order="zyx", pixel_size=(.1, .1, .4))
raw.update_source(configured_source)
```

- A file or array defaults to channel 0 and preserves the Blender label. A `SourceModel` supplies its own channel, name and reference level. Explicit `name=` overrides either label without modifying the caller’s model.
- Incoming data supplies the calibration. Files use reader metadata. Arrays accept XYZ `pixel_size` or `affine`, or `scale` and `translate` in array order. The unit must match the holder.
- Omitted `resolution` preserves the applied sampling mode. A fixed file level must exist in the incoming file. Arrays use level 0 and explicit models use their selected level. In RAM, `None` and `"dynamic"` request adaptive sampling. File caches and label meshes require fixed levels.
- Replacement keeps applied storage. Use `update_storage()` to move a grid between storage locations or change levels while keeping registration. Keep pending GUI edits separate from applied settings. A failed replacement leaves the current binding intact.
- Creation reserves a slot and queues an import. Replacement validates and rebinds the existing node, preserving its links and shaders. Label mesh replacement uses the same source parsing with its own product constraints.

**Check** file, NumPy, lazy array and explicit model parity. Verify label and affine behavior, unchanged node identity and links, independent siblings, failed reads, linked inputs and cancellation.

## 3. Expose granular recipes and remove dataset append methods

Implemented. The dataset append methods and their separate request builder are gone. Use one object edit to batch scripted recipes. The GUI and dataset constructors share channel construction with scripts and retain their own reload associations. Scripted channels follow live Blender links and remain independent of panel reloads.

```python
with ds.multichannel("Cells") as cells:
    signal = micn.recipes.volume(cells, data, name="Signal")
    outline = micn.recipes.surface(cells, data, name="Outline", iso_threshold=.4)

with ds.labelmask() as labels:
    objects = micn.recipes.labelmask(labels, segmentation, name="Objects")
```

- Expose `volume`, `surface` and `labelmask` from `micn.recipes`. Accept the active graph and a file, array or configured source. Return the actual `VolumeChannel` or `MeshChannel`. Choose the recipe by function, independent of graph name.
- Share graph construction between the public recipes, GUI, default loaders and reloads. Build on `import_grid()`, a file-backed mesh import operation, `add_channel()` and exposed inputs. Preserve the association between each managed import and its output. Use `channel.import_node` for edits.
- Wire the graph during the edit. Apply metadata-dependent thresholds, histograms and material defaults when preparation completes. Keep a single batch per edit and coordinate all affected trees together for dataset imports. Avoid one export, RAM read or holder resize per recipe.
- Retain the current file-storage requirement for label meshes. `obj.import_mesh()` and `micn.recipes.labelmask()` use temporary files on a RAM holder and reject explicit RAM storage. Keep storage choices on the import.
- Replace append examples, tests, stubs and reference entries. Preserve independent custom graphs, placement, timing, name deduplication and selection.
- Review public `dynamic_scale` separately against `resolution`, including the distinction between reference level and dynamic sampling.

**Check** appending through a reopened holder, duplicate labels, simultaneous surface and volume, fixed and dynamic grids, label meshes, mixed storage, one coordinated update and unchanged custom graphs.

## 4. Separate shader capacity from source slots

Implemented. Each volume or surface combiner starts with one input. Adding a channel uses the first unlinked input, growing that combiner by one only when full. Existing graphs keep their positions and spare inputs. The same Blender group node stays connected when its definition grows, preserving muted links, manual wiring and animation. The extra slots preference and source-based sizing are gone.

The bundle socket identifies a branch and the live material link determines its position. `channel.shader_slot` returns `None` for an unmanaged or disconnected output. `channel.shader.slot` requires a connected branch. New shader frames have independent identifiers for their child nodes. A surviving shader no longer reserves a deleted import’s ID. Histogram updates follow the channel to its live branch.

**Check** sparse file indices, many imports feeding one channel, one import feeding several channels, mixed shader outputs, missing branches, manual rewiring and saved scenes.

## 5. Separate import identity, recipe association and read sharing

Implemented. Blender's Duplicate operator copies custom properties, including UUIDs. Use different lookups for each operation.

| Operation | What identifies the target |
| --- | --- |
| Edit an import | The exact Blender node in its owning tree. Check that the same instance and applied settings survive a delayed job. |
| Resolve applied data | `_MiN_binding_id` is a UUID for one prepared input. Siblings and copies can share it. A replacement gets a fresh UUID on commit. Affine edits keep it. Older scenes can use their graph key until rebound. |
| Reload GUI channels | The [recipe code](../../microscopynodes/blender_objects/recipes.py) uses the original recipe channel, the live bundle socket and the import feeding the slicing path. `_MiN_source_id` remains the local suffix for named helpers. An unconnected duplicate inherits the properties but does not own the recipe. |
| Read pixels | Source selection, sampling, normalization and view determine eligible sharing. A binding can split into different views and independent bindings can reuse a compatible read. |

The reader groups live requests by applied UUID within a holder. There is no Python registry of node identities. Databpy resolves owning objects. Nodebpy supplies typed group wrappers and rebuild helpers. A scene reopen or undo resolves the current nodes again. [Targeted checks](../../tests/test_recipe_reload.py) use Blender's duplicate, undo, redo, save and open operations.

**Check** duplicate nodes, mixed calibration, divergent crops, removal, independent replacement, partial recovery, rename, undo and reload without overwriting custom graphs.

## 6. Reduce holder metadata and review older scenes

Implemented. The holder keeps placement, timing, packed samples, reader registration and the default storage location for new imports. New holders omit `_MiN_source` and `_MiN_scale`. Existing copies of these fields are ignored. Selecting a reload target uses the applied sockets and cache policy of bound GUI recipes. Independent scripted imports and pending node edits stay outside that selection.

- One file and one storage/scale choice populate the panel. Selecting a different source can read its metadata.
- Different files or in-memory arrays have no single file-panel target. Show the reason, keep the target clearable and direct edits to the nodes or Python.
- A single file with mixed locations, directories or scales supports settings-only updates. Avoid replacing distinct data settings with one panel choice.
- With no bound recipes, keep the current file selection available for creating recipes.

### Saved scenes

Opening a file and inspecting its graphs do not start a reader or fetch source data. Blender can display packed samples and existing file artifacts while the original source is unavailable. Restart RAM Reader attempts to reopen applied bindings and retains packed samples for offline sources. Rendering depends on the saved graph, its required node definitions and any external artifacts. Editing also needs a recognizable managed path.

| Older scene feature | Editing behavior |
| --- | --- |
| Storage inferred from sockets | Keep the resolved cache directory. Use a holder hint only when it resolves to the same location. An ambiguous location needs an explicit choice. |
| Linked affine helper | Read static managed matrices. On edit, migrate only the selected instance. Preserve shared definitions and reject custom or animated controls that would be overwritten. |
| Name-based bundle links | Accept a recorded name that resolves to an existing socket. A settings update can assign the socket identifier. |
| Modifier inputs and timing | Keep legacy threshold and inclusion controls in place. Migrate managed timing and group interfaces during explicit updates, preserving links and animation. |

There is no general 3.x conversion on file open.

**Check** that opening a saved scene requires no source I/O, mixed storage remains independent and missing sources retain saved samples. Distinguish rendering an older graph from editing it.

## 7. Check the scripting workflows and reference

Implemented.

- [Edit imports](examples/edit_imports.py) reopens a holder, replaces the input shared by two channels, compares requested and applied storage, applies a file export and returns to dynamic RAM streaming. The appended surface recipe gets its own import.
- [Mixed channels](examples/mixed_channels.py) uses one import for a volume and its surface. [File masking](examples/file_graph.py) combines two imports. Neither derived mask output has a unique `import_node`.
- [Contract checks](../../tests/typing/check_contract.py) compare public exports, recipes and graph overloads with the design stubs. The [reference tests](../../tests/test_public_api.py) check the rendered groups and socket types against the runtime API. Each import group documents the model, file and array forms of `update_source()` separately.

**Check** targeted example scripts, runtime signatures, positive and negative type checks, and generated reference pages. Keep the handwritten Python guide separate.
