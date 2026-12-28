# Editable microscopy volume imports

**Status** Phases 1–3 and 5 implemented as a follow-up to the [Python API implementation](implementation.md), [node rewrite](node_rewrite.md) and [RAM rewrite](ram_rewrite.md). The GUI, Geometry Nodes Add menu and `import_grid()` now create the same custom volume node. Each node can select its own location and scale. All RAM imports share one budget.

## Decision

Use a Python `bpy.types.GeometryNodeCustomGroup` for the user-facing volume import. Assign the existing **Import Microscopy Volume** Geometry Nodes tree directly to its `node_tree`. Instances share the implementation and have independent RNA properties and input sockets. No per-file copy of the group, nested import node, C changes or nodebpy changes are planned.

An import is one node in one managed object. A volume channel and a mesh channel reading the same grid use one allocation. Two import nodes reading the same file can have different storage, scale and transform. Keep label mesh imports on their current file-backed path. An isosurface made from a grid is still a grid import.

### Evidence and remaining checks

An isolated Blender 5.2.0 LTS probe evaluated a Python custom group, changed its geometry from an enum callback, and used different menu choices on instances sharing a tree. A fresh process restored the saved properties and links. With the class absent Blender showed an undefined node, but the simple graph still evaluated changed socket values. Registering the class restored its type. This is a useful fallback observation, not a guarantee of streaming or portability.

Substituting the custom group in the mixed microscopy example preserved the volume and 1,664 mesh vertices. Include off/on produced 0 and 1,664 vertices. The typed nodebpy wrapper returned a float grid. Copying the containing tree preserved the shared implementation and independent inputs. Our import validator rejected the custom class. Phase 1 subsequently verified the Add-menu and duplicate operators in Blender 5.2.6, affine undo/redo, and file-backed evaluation in a fresh process. Re-enabling the class can temporarily leave the grid's inferred type as `DYNAMIC`. The typed wrapper refreshes Blender's group interface in that case.

## Using the current node

**In RAM** — Edit the file, channel or scale, or switch the location to RAM. Blender waits 300 ms after the last edit and schedules a read using the latest settings. A new path refreshes its metadata automatically. Changes during rendering or another import wait until Blender is available.

**File caches** — Change the file or URL and click the refresh icon to read its metadata. Select a channel, fixed scale and location, then use **Apply Import Settings** to allow the export.

Right-click for **Reload Source** to force a new read using the selected settings, or **Restart RAM Reader** to restart streaming across active datasets. Editing the node leaves its existing grid live until the replacement succeeds. The refresh icon only reads metadata. Include, Normalize, affine and shared RAM preferences remain live.

A node added through the Geometry Nodes menu inside a managed object inherits the holder's storage default. For a file cache choose a fixed level and, for Path, an existing directory. Nodes in the same object can use different locations. During a modal export, click **Cancel** on the initiating node or press Esc. The prior binding stays live. Synchronous Python calls and in-process array exports cannot be interrupted this way. Shared RAM settings apply globally.

## What the user edits

| Control | Owner and effect |
| --- | --- |
| File and channel | Node properties. Browse a file or URI, read metadata on explicit selection or refresh, then list the source channels. Keep the node label independently editable. Show a session array as such. |
| Scale | Instance enum with Dynamic first for RAM, followed by readable levels with index, dimensions and spacing where available. Fixed levels refer to reader indices. Show the effective loaded level separately. |
| Location | Same four choices and labels as the import panel. Store the policy on the instance even when several policies produce VDB files. |
| Storage settings | Collapsible, conditional section. For Path show the editable directory. For Temporary and With Project show the resolved destination and any save requirement. For RAM show the controls below. |
| Shared RAM budget | Global add-on preference in MiB for all streaming imports. |
| RAM culling | Reuse the panel's view and slice-cube policy initially. Show shared settings as shared. Keep one projection calculation per scene refresh. |
| Affine, Normalize, Include | Keep the current linkable sockets, affine controls and recipe modifier links. Preserve socket identifiers, animations and incoming links. |
| Volume, Grid | Keep both outputs, types and downstream links. |
| Status and actions | Show applied location, pending edits, progress or last failure. Offer Apply Import Settings for file exports, Reload Source and, for RAM, Restart RAM Reader in the node context menu. |

Use `draw_buttons()` for metadata and actions. Hide implementation sockets on the instance, including the VDB template, packed offsets and scale mode. Keep existing technical socket names. Expose a compact affine section using the current matrix or component representation. Test layout at normal node width. Use a popover for long paths or details if necessary.

Populate dynamic enums from small metadata descriptors. Keep enum strings alive while Blender uses them and give entries stable numeric values independent of display order. Never read a file, export data or start work while drawing or querying enum items. A saved selection must remain legible when offline. An unavailable channel or level requires explicit correction. Never silently reinterpret an old menu index against another file.

## Blender owns the configuration

- The holder supplies defaults for **new** imports. Resolve them at creation. Changing a default leaves existing nodes alone. Keep the shared preference live.
- The editable node properties represent requested settings. Existing hidden sockets describe the data actually bound to Geometry Nodes. Persist only missing applied facts such as cache policy and requested directory where the resolved artifact cannot identify them. Derive pending changes from these values. Avoid a second serialized source model or a persistent Python registry.
- Keep the physical affine on the import. For a level change preserve manual registration and physical extent using reader level transforms, including origin offsets. Do not apply level spacing twice. Replacing the source explicitly follows `update_source()` calibration rules. Reject writes to linked or animated controls that would have to change.
- Use `SourceModel` temporarily for validation and preparation. Keep storage and budgeting out of the data model for an array. A running stream owns transient arrays, reads and delivery state. An array URI alone cannot reconstruct an anonymous array after reopening. Keep working bound data where available and ask for a replacement source if a requested read is impossible.

## Python interface

The [first cleanup pass](cleanup.md) centralizes live reads on the typed import. `is_bound` includes hidden and offline bindings. `is_ram` reports packed storage even if the reader is stopped. `requested_settings` and `applied_settings` each return a fresh immutable snapshot. `apply_settings()` commits pending controls synchronously, including any file export. `update_storage()` starts from the applied source.

```python
with ds.multichannel("Cells") as cells:
    dna = cells.import_grid(path, channel=0, name="DNA", resolution=None, cache_option="IN_RAM")
    membrane = cells.import_grid(path, channel=1, resolution=2,
                                 cache_option="TEMPORARY")
    cells.add_channel("Signal", grid=dna.o.grid)

# Apply an explicit change to one existing node.
cells.sources["DNA"].update_storage(cache_option="PATH", cache_path=directory,
                                    resolution=1)
```

Keep `import_grid()` returning the typed `ImportMicroscopyVolume` wrapper for paths, arrays and configured sources. Retain the low-level group constructor for ordinary nodebpy graphs. Only managed imports need holder services.

- Use keyword-only `cache_option` and `cache_path` to override the holder default. RAM imports always participate in shared planning.
- Preserve current resolution semantics. RAM defaults to Dynamic. A file cache uses the source level when omitted and rejects explicit `"dynamic"`. In the UI, changing Dynamic to file storage prompts for a fixed level before Apply. Arrays have one native level. Respect the current restrictions for a preselected `SourceModel`.
- On `update_storage()`, omitted fields retain their applied values. When moving a dynamic import to disk, the current reference level becomes fixed. Pass `resolution=None` to return to Dynamic in RAM. A location change drops inactive options and validates required fields. Keep `update_source()` scoped to the node and preserve its storage policy. Expose applied settings through typed properties. Python calls validate and apply synchronously, while GUI actions use the modal job path.

## Implementation sequence

### 1. Register and recognize the custom group

Build the Python node class alongside the [existing group](../../microscopynodes/nodes/geometry/utilities/import_microscopy_volume.py). Register before menu and file-load handlers, unregister in reverse. Keep built-in groups readable in existing graphs and retain the low-level nodebpy constructor. Use a shared implementation tree per existing affine variant. Copying a node must never mutate that tree or copy an active job.

Centralize recognition of ordinary and custom microscopy imports in [sources.py](../../microscopynodes/blender_state/sources.py). Check the managed interface and holder association. Audit exact type, `bl_idname` and `type == "GROUP"` tests in discovery, RAM collection, updates, recipe reloads and menus. Extend type hints and preserve `_from_node()`. A user group that merely has a Grid output must not be adopted.

**Exit check** Repeat the evaluation probe as a targeted test. Check typed access through `obj.sources`, `channel.import_node`, affine updates and RAM collection. Test saving, reopening, copying a tree and registering again. In the Blender UI verify menu drawing, node duplication and undo/redo.

### 2. Establish node-local settings and one update path (implemented)

Reuse [panel](../../microscopynodes/ui/panel.py) labels, metadata readers, cache resolution and source validation. Add the controls above behind the new builder. Keep the old binding live during edits. Read applied inputs for streaming until a change succeeds. Share validation and request construction between the node, [node updates](../../microscopynodes/blender_state/node_updates.py), [editing sessions](../../microscopynodes/blender_objects/editing.py) and GUI recipes.

Queue RAM edits on a main-thread timer. Require explicit Apply for file exports. Reload forces a reread even if settings match. Restart uses the existing shared reader restart and discloses its scope. Include and Normalize keep their current immediate behavior. Affine changes replan the affected view. Never export VDBs from an RNA callback.

**Exit check** Two nodes sharing a tree implementation can show different menus. Unapplied changes survive save/reopen without switching the active data. Invalid metadata, missing directories and cancellation preserve the old result, links and edited shaders.

### 3. Prepare mixed storage without replacing unrelated imports (implemented)

[bind_pending_imports](../../microscopynodes/blender_state/import_pipeline.py) submits one ordered batch with per-target destinations. File exports finish before the first RAM read. Each source keeps its original slot throughout preparation. VDB names distinguish the level, channel and local single-file revision. Use **Reload Source** for in-place edits to remote or directory stores, where checking every chunk would require reading the store.

Stage results before committing a multi-import edit. Validate holder, tree, node, source revision and request generation again on completion. Commit bounds, origin compensation, recipe links and holder packing once for the combined result. Drop stale results after deletion, undo or superseding edits. Clean up job-owned temporary resources on failure. Keep previously usable data until replacement is ready.

In [Dataset._apply_batch](../../microscopynodes/blender_state/dataset.py), derive packed-data enablement and stream lifetime from the final set of RAM bindings. A file job with no stream must not detach another node's reader. Retain the holder stream while any RAM binding remains, including excluded nodes. Release old ranges after successful replacement and detach on the last removal. A copied or independently changed import must not overwrite a sibling sharing its old recipe identifier.

**Exit check** In one edit create RAM, Temporary and Path imports, including two levels of one file. Switch one in both directions while a sibling streams through frame changes. Check With Project on saved and unsaved files, partial job failure, last-RAM removal and storage changes on a node feeding several outputs.

### 4. Keep a single shared RAM budget (individual budgets discarded)

All active datasets use the shared add-on preference. Visible holders divide it among distinct views. Identical compatible requests can share reads, cache entries and packed samples. Fixed and dynamic scale remain per import.

### 5. Integrate builders, reload and saved scenes (implemented)

The Add menu resolves the managed object that owns the edited modifier tree. A missing or ambiguous owner leaves the import unbound. The panel sets defaults for recipe imports. Settings-only changes preserve storage, while data reloads target the recipe imports and retain independent nodes.

Ordinary geometry groups stay in place. The applied Source and cache sockets determine their location, using holder defaults only when the locations agree. If the location cannot be inferred, `cache_option` returns `None` and an edit requires an explicit location.

Opening a saved scene and calling `Dataset.from_holder()` leave the reader stopped. Blender saves the packed samples in the holder mesh, including the crop and scale visible at save time. The saved frame can be displayed offline. Use **Restart RAM Reader** on a RAM node or in the panel, or run `bpy.ops.microscopynodes.restart_reader()`. This restarts the shared worker for active streams and resumes suspended holders in the current scene. It reads applied inputs without applying pending edits, rebuilding the graph or exporting VDBs.

Unavailable files and anonymous arrays keep their saved ranges while other readable sources stream. Restore the file and restart again, or replace the source. A fresh-process test also verified saved surface evaluation with the extension missing. Editing and streaming require the extension.

See the [mixed-storage example](examples/file_graph.py) and [saved-scene checks](../../tests/test_saved_streams.py).

## Targeted validation map

| Area | Existing tests to extend or run selectively |
| --- | --- |
| Custom group, sockets and typed access | `test_node_api.py`, `test_import_grid.py`, `test_node_updates.py`, `test_import_affine.py` |
| Mixed jobs, GUI parity and rollback | `test_import_pipeline.py`, `test_import_defaults.py`, `test_ram_reload.py` |
| Budget planning and request identity | `test_ram_requests.py`, `test_ram_planning.py` |
| Shared reads and late results | `test_shared_reads.py`, `test_read_chunks.py`, `test_ram_delivery.py` |

Use small local multiscale fixtures and isolated Blender profiles. Keep UI checks separate from headless evaluation. Run the relevant cases per phase, with no full suite or performance benchmark implied.
