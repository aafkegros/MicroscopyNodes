# Progressive RAM loading

[RAM streaming](ram_rewrite.md) · [Labelmask pipeline](ram_labelmask.md) · [Remote read benchmarks](virtual_rechunk.md)

## Decision

An interactive **new** RAM dataset in Dynamic mode may show an inexpensive native preview and then refine through each eligible native level to the current target. The first useful view should include all enabled products, including grids, surfaces and labelmasks. The cost of the preview is extra work. Measure time to first interaction and time to the target separately.

Blender owns the applied geometry, offsets, mesh slots, affine, input controls, shaders and requested scale mode. Keep pending work in the existing streaming session. Never write a preview resolution back to the Scale menu, create a second dataset or duplicate the graph. Use the existing Dask reader, decoded block cache, shared input budget, mesh safety checks and holder. The shared RAM Loading switch below the budget defaults to **Progressive**. **Single Scale** goes directly to the current target and bypasses any remaining intermediate levels during refinement. Both modes respect Dynamic resolution, culling and the shared budget. Fixed-scale imports remain fixed.

| Situation | Intended behavior |
| --- | --- |
| New interactive Dynamic RAM import, Progressive | Start at a cheap overview if worthwhile, then advance one native level per update |
| Fixed level, synchronous Python, background or render | Wait for the requested result |
| Explicit data replacement, append or restart | Retain usable geometry until replacement succeeds |
| Reopen a saved scene | Show the saved holder, resume on explicit Restart RAM Reader |
| File-backed imports | Keep the existing export path |
| Mixed storage | Preserve file readiness requirements and limit preview work to eligible RAM products |

## Phase 1. Select the preview

Compute the ordinary Dynamic target first. The additional planner takes that plan, the same native levels in finest-first order, current frustum (including slice constraints), per-input budget and any rejected meshes. Return a separate preview plan or no preview. Use existing block selection, origin, step and clipping, with no reads, scene writes or reader submissions. Leave the live import path unchanged during this phase.

Start with these internal heuristics, subject to measurement.

- Limit preview samples to 8 MiB at the native dtype and to the existing per-input allocation, whichever is smaller. Count the dense crop as for the normal target.
- For remote data, limit the preview to 256 estimated storage reads. Use the physical chunk layout for unsharded Zarr, including ragged edges and grouped Dask blocks. Use logical block counts as a proxy where the physical layout is unknown. This is a cold estimate. Cache hits, retries, compression, sharding and connection speed affect actual costs.
- Score each view by its fraction of the byte ceiling and, remotely, the read ceiling. Use the larger fraction. Skip targets within both ceilings. Select the finest eligible coarser native level with at most a quarter of the target score. This is a relative work heuristic, not a latency prediction.
- Skip culled views, single-level data and generated strides. Never synthesize a preview by subsampling the same backing array. Skip invisible and rejected candidates. If no suitable overview exists, keep the normal target.

Validate against Dino overview and narrow views, different budgets, local arrays and a synthetic thin-chunk pyramid. Compare the preview selector's estimates with measured cold reads for both products. Keep measurement scripts independent of runtime imports from design files.

### Phase 1 measurement

One full-view run on [FIBSEM_dino_masks.zarr](https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr) with a 64 MiB input allocation per independent test. The probe opened s2 through s4, used the existing remote Dask layout and called `Plan.read` with a fresh decoded block cache for each result. Counts are calls to `RemoteStore.get` after opening metadata. The timings include read, decode and XYZ assembly. They exclude metadata discovery, meshing, process transfer and Blender updates. Server and network caches may be warm.

| Level | Logical blocks | Estimated reads | Observed per channel | Volume (0) | Chromosomes (1) |
| --- | ---: | ---: | ---: | ---: | ---: |
| s4 preview | 32 | 232 | 232 | 0.50 s | 0.42 s |
| s2 target | 1,044 | 8,316 | 8,316 | 14.57 s | 14.39 s |

s3 fits the byte limit but would require 1,044 reads. The read ceiling therefore selects s4. Each pyramid level has separate storage keys, so the preview adds work before the final result. This experiment measures the opportunity for an earlier first view. End-to-end responsiveness still needs testing after integration.

## Phase 2. First interactive commit and refinement

Choose previews only for eligible modal loads in the import pipeline. Resolve placement, timing and calibration from the original dataset. Stage a complete first view with the usual products, sharing equivalent deliveries. Channels that already have a cheap target use it directly. Publish once through the existing dataset construction hooks, attach the stream and return control to the user.

Invalidate the temporary planning decision on attachment so an unchanged viewport still requests refinement. Let the next normal scene refresh recompute targets from Blender, including current Include inputs, transforms, visibility, frame and budget. Keep the resident preview visible until the complete replacement passes the current-request checks. Avoid repacking the holder per individual channel. Report the resident and requested levels separately while refining. A failed refinement should retain the last complete holder and report the failure without a retry loop.

### Phase 2 implementation

The import pipeline opts in only for modal, new Dynamic RAM datasets in the UI. Each delivery selects its own overview during preparation. Attachment clears the temporary choice and invalidates the view for preview deliveries. Registration and the existing scene timer then select the target from live nodes, even without navigation. A completed grid or label result waits in the stream until its siblings are ready. A changed request supersedes that result. Every step uses the same holder, bindings and reader registration.

After each successful delivery, compare the resident voxel spacing with the new Dynamic target. Select the next finer visible native level between them that fits the current budget. For Dino with a full-view target of s2, the expected sequence is s4 → s3 → s2. The initial preview ceilings only apply to s4. Keep no queue of future levels. When the target becomes coarser, go directly to it. When a mesh exceeds the safety limit during refinement, stop that mesh at a safe level for the current view while other products continue. Synchronous requests and renders bypass intermediate levels.

Targeted tests in `tests/test_progressive_loading.py` drive the timer manually with a small four-level Zarr pyramid and the real reader process. They cover shared volume and surface inputs, label meshes, a failed refinement, changes to Include and budget, and imports that bypass previews.

## Phase 3. Visualization and calibration

Each provisional peak normalizes only its own level. The target establishes the first nonzero peak used for later views. The raw grid multiplies packed values by Original Maximum, independent of the display bounds. An explicit override of that multiplier also changes the raw output.

Initialize contrast, alpha, surface threshold and other visualization defaults once when building the dataset. Blender owns them from then on. Streaming never writes these controls, even when they still match the original defaults. A preview-derived threshold can be less suitable for the target distribution. Users can adjust it directly in Blender.

Update Original Maximum, VDB Minimum, VDB Maximum and the existing histogram display from target data. Large targets first use a sampled histogram, then the full histogram from the reader. Both updates leave visualization settings alone. No comparison values or edit tracking are needed. Label meshes retain integer IDs, the existing color mapping and the applied mesher configuration. The holder applies the new crop origin and voxel size once.

## Phase 4. Integration and failure checks

Test mixed grid and label deliveries, file-backed siblings, multiple holders and differing per-channel targets. Verify cancellation before the first commit, stale results during navigation, source changes, budget changes, disabling a channel, deletion, undo, failed reads and excessive topology. Save and reopen a preview offline. Explicit restart should replan from live bindings. Verify renders and synchronous callers never return a provisional result. Measure transient memory overlap, holder write stalls, first interaction and total loading time with real remote data.

## Phase 5. Navigation experiments

Separately test retaining the current result while moving, fetching a preview only if the visible region needs it, and refining after a short pause. Compare with current debouncing and cancellation. Measure wasted reads, remeshing, perceived latency and extra memory. Evaluate navigation-specific behavior separately from initial progressive loading.
