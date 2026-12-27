# Import API cleanup

Follow-up to the [custom import node](import_node.md), [Python API](implementation.md) and [RAM reader](ram_rewrite.md) plans. Work in three independently testable passes. Keep saved Blender objects, modifiers, nodes and sockets authoritative. Keep one shared RAM budget and one worker. Opening a scene must leave the saved samples visible until the user restarts streaming.

## 1. Import access and settings

- Put the interpretation of source identity, applied storage and resolution in the import access code. Use the same cheap predicates for raw node traversal and typed wrappers. Keep evaluated Include, animation, visibility and culling decisions in request collection. A disabled node can still be bound.
- Expose `is_bound`, `is_ram`, `requested_settings`, `applied_settings` and synchronous `apply_settings()` on volume import wrappers. Keep `path`, `channel_index`, `affine`, `resolution`, `cache_option` and `cache_path` available individually. Keep mesh calibration and source replacement independent of grid storage.
- Read a small immutable named tuple on demand. Fields are `path`, `channel`, `resolution`, `cache_option` and `cache_path`. Translate the Blender Dynamic enum into `"dynamic"`. Keep the actual reference level available for calibration and reopening. The tuple is a snapshot for a single call, never a second registry.
- Read pending changes from node controls and applied settings from sockets plus the cache policy where needed. A legacy group has only applied settings. Preserve its sockets and require an explicit choice when the cache cannot be identified.
- Use one validation and request path for the GUI and Python. Applying reads requested settings. A storage-only change starts from the active binding. Preserve automatic RAM updates, explicit file exports, cancellation, stale-job checks and the last usable grid.

**Checks** Read the same wrapper after direct socket changes. Verify pending edits, save/reopen, validation failure, legacy groups, linked controls, copies, hidden siblings, mixed storage, restart and API annotations. No source I/O during lookup or redraw.

## 2. Import preparation and binding

- Trace a single import from `import_grid()`, a recipe, a replacement and a reload. Identify which fields belong to the requested edit, a worker payload, a generated file or the running job.
- Review `ImportRequest`, `ImportBatch`, `SourceImport`, `ChannelImportModel` and `ImportJob` against those lifetimes. Remove duplicate fields and conversions where the same information is already available. Keep Blender references in the main process and serialize only inputs the worker needs.
- Make preparing and binding one import the common operation. Dataset coordination reserves slots, groups compatible work, validates all targets, updates placement and timeline once, and applies recipes and scene settings. Preserve order and avoid one worker or mesh rebuild per channel.
- Audit compatibility against released Blender files. Keep fixtures for supported ordinary groups. Remove development-only fallbacks only after identifying their provenance. Review the public `"current"` resolution default separately, preserving omission, explicit `None` and fixed levels in signatures and type hints.

**Checks** Compare GUI and Python bindings, multi-source appends, settings-only updates, and mixed batches. Inject a failed source, cancellation and a changed target during a modal export. Verify that working data and custom links survive and temporary resources are released.

## 3. RAM lifecycle and packing

- Consolidate source recovery for explicit restart and retained imports. Discover bound RAM nodes from Blender, retry missing sources independently, and derive status from the current jobs and their errors.
- Move the choice between fresh samples, retained packed samples and offline ranges into streaming code. Give the holder a small packing operation that accepts ranges and returns offsets. Keep node lookup, unavailable-source handling and socket updates outside that operation.
- Retain one shared budget, compatible read sharing, resident-byte accounting, cancellation and stale-result rejection. Release ranges when the last binding disappears. Keep offline samples readable while other channels advance.
- Recheck responsibility for timer registration, reader teardown, undo and scene changes. Avoid persistent Python mirrors of node configuration.

**Checks** Reopen a mixed scene in a fresh process with and without the extension. Compare packed samples before restart, then exercise missing files, anonymous arrays, retry, animated Include, crop changes, shared offsets and final removal. Verify the low-level packing operation independently.

After these passes, evaluate real scripting workflows before planning further API changes. Run targeted tests for each pass.
