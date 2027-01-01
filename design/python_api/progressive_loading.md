# Progressive RAM loading

[RAM streaming](ram_rewrite.md) · [Labelmask pipeline](ram_labelmask.md) · [Remote read benchmarks](virtual_rechunk.md)

## Decision

An interactive **new** RAM dataset in Dynamic mode may show one inexpensive native preview before refining directly to its normal target. The first useful view should include all enabled products, including grids, surfaces and labelmasks. The cost of the preview is extra work. Measure time to first interaction and time to the target separately.

Blender owns the applied geometry, offsets, mesh slots, affine, input controls, shaders and requested scale mode. Keep pending work in the existing streaming session. Never write a preview resolution back to the Scale menu, create a second dataset or duplicate the graph. Use the existing Dask reader, decoded block cache, shared input budget, mesh safety checks and holder. No new public parameters or preferences.

| Situation | Intended behavior |
| --- | --- |
| New interactive Dynamic RAM import | One preview if worthwhile, then the current target |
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

## Phase 3. Visualization and calibration

Treat the preview peak, histogram and automatic thresholds as provisional. Establish the normal first-signal scale at the target, preserving original intensities for unnormalized grids. Respect explicit ranges, thresholds, palettes, custom links and user edits during refinement. Only replace automatically initialized defaults that remain unchanged. Keep any comparison values temporary. Defer expensive preview histogram refinement when the target is pending.

Mesh each selected label level using its applied backend and parameters. Preserve integer object IDs, instance colors and the existing node affine. A coarser pyramid level can omit small labels. Apply crop origin and voxel size once. Reuse the normal mesh safety fallback and avoid reloading an already resident preview when it becomes the best safe target.

## Phase 4. Integration and failure checks

Test mixed grid and label deliveries, file-backed siblings, multiple holders and differing per-channel targets. Verify cancellation before the first commit, stale results during navigation, source changes, budget changes, disabling a channel, deletion, undo, failed reads and excessive topology. Save and reopen a preview offline. Explicit restart should replan from live bindings. Verify renders and synchronous callers never return a provisional result. Measure transient memory overlap, holder write stalls, first interaction and total loading time with real remote data.

## Phase 5. Navigation experiments

Separately test retaining the current result while moving, fetching a preview only if the visible region needs it, and refining after a short pause. Compare with current debouncing and cancellation. Measure wasted reads, remeshing, perceived latency and extra memory. Add intermediate levels or navigation-specific behavior only if measurements justify the additional work.
