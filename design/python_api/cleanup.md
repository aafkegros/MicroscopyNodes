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

Implemented. Blender owns the live bindings. Each job keeps references and snapshots only for the duration of preparation and application.

- Recipes, scripted edits, replacements and reloads use `SourceImport.plan()` to select products and storage per source. A plan copies the affine and retains lazy data. `ImportBatch` orders the plans and supplies dataset defaults, bounds and timing.
- `ImportRequest` holds the batch, Blender targets, stale-edit checks and optional visualization settings. `ImportJob` owns the pending worker, staged RAM reader and temporary replacement directory. It reads the batch from the request.
- Check each file cache separately. Export anonymous arrays locally. For modal imports, send reopenable cache misses to one file worker. It returns only `ChannelImportModel` products keyed by slot and kind. Validate those keys before merging into the original plans.
- Validate the intended targets before changing placement or packing. The same binding helper applies a prepared grid or mesh to recipe and explicit nodes. Dataset coordination handles placement, timeline, recipes and scene settings once.
- Keep ordinary groups where the existing sockets and names are sufficient. Some older group names and affine helpers shipped in 3.1.4. Full 3.x migration is outside this pass.
- Keep `update_storage(resolution="current")`. Omission preserves the applied RAM mode or uses the reference level for file storage. Explicit `None` requests dynamic sampling and an integer pins a level.

**Checks** Compare GUI and Python bindings, multi-source appends, settings-only updates, and mixed batches. Inject a failed source, cancellation and a changed target during a modal export. Verify that working data and custom links survive and temporary resources are released.

## 3. RAM lifecycle and packing

Implemented. The holder stores the samples and the import nodes describe their ranges. A running stream owns only the work needed to deliver new views.

- `recover_channels()` starts from live RAM imports for both explicit restart and retained bindings during import. It reuses active deliveries, resolves applied source settings for other bindings and reports failures independently. Restart retries unavailable sources. An ordinary edit can keep their last saved ranges.
- `_pack_samples()` selects new arrays, unchanged ranges and offline samples. It shares compatible ranges after comparing their bytes. `Holder.pack_volume_data()` writes the flat arrays to XYZ positions and returns aligned vertex offsets. The stream publishes offsets after the write succeeds.
- `reconcile_imports()` refreshes an active reader or compacts a suspended holder directly from its sockets. Removing the last live binding releases the reader. Any remaining offline bindings keep their saved samples until they too are removed or replaced.
- `streams.py` manages the shared reader, timer and Blender handlers. A scene refresh rebinds after undo, releases inactive work and derives status from that scene’s active jobs. The shared budget, compatible reads, resident-byte accounting and stale-result checks still apply.

**Checks** Reopen a mixed scene in a fresh process with and without the extension. Compare packed samples before restart, then exercise missing files, anonymous arrays, retry, animated Include, crop changes, shared offsets and final removal. Verify the low-level packing operation independently.

After these passes, evaluate real scripting workflows before planning further API changes. Run targeted tests for each pass.
