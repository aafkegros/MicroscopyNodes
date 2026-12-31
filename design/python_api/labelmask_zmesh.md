# In-memory label meshing on FIB-SEM crops

[Benchmark script](labelmask_zmesh.py) · [Measurements](labelmask_zmesh.csv) · [Synthetic full-grid and bounding box comparison](labelmask_gn.md)

## Data

Crops from [FIBSEM_dino_masks.zarr](https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr/.zattrs) at EMBL, using all six label channels and excluding channel 0 (intensity). Each row in the results measures a single channel. The five regions come from the same specimen. They are illustrative, not independent samples of microscopy workloads.

| Level | Voxel spacing | Start Z, Y, X | Shape | Region |
| --- | ---: | --- | --- | --- |
| s0 | 20 nm | 384, 704, 704 | 128³ | Small field at native resolution |
| s2 | 80 nm | 48, 128, 128 | 128³ | Coarse overview |
| s1 | 40 nm | 96, 256, 256 | 256³ | Same field as s2, finer resolution |
| s3 | 160 nm | 0, 0, 0 | 116 × 178 × 189 | Entire level |
| s4 | 320 nm | 0, 0, 0 | 58 × 89 × 95 | Entire level |

## Historical dynamic resolution estimates

The following estimates predate native input budgeting. See [RAM labelmask validation](labelmask_streaming.md) for the current planner and measured reader costs.

The original streaming planner divided its 512 MiB default among active holders, then among distinct visible requests within each holder. Compatible repeated uses can share. A separate EM channel also takes a share. A quarter is reserved for the block cache. The fit check estimates 24 bytes per voxel over the selected block extent, plus at least one decoded block. The tables assume a cold start with no previous samples. Blender allocations for evaluated meshes and GPU memory are outside that budget.

For an isolated cubic crop, the rough planning minimum before block overhead is 64 MiB for 128³ and 512 MiB for 256³. Their raw uint16 arrays occupy only 4 and 32 MiB respectively. An exact 256³ extent therefore just misses the default budget even for one channel. Frustum selection also rounds out to chunk boundaries.

Using the native levels and chunk sizes with `plan_dynamic` on the entire uncropped specimen yields the following choices for one holder. This is a planning check, not an integrated streaming test.

| Shared limit | One label channel | EM + one label | All seven channels |
| --- | --- | --- | --- |
| 256 MiB | s3 | s3 | s4 |
| 512 MiB | s3 | s3 | s4 |
| 1024 MiB | s2 | s3 | s3 |
| 2048 MiB | s2 | s2 | s3 |

The full s4, s3 and s2 levels need approximately 15, 119 and 949 MiB per distinct request. A closer view can select a finer native level when fewer blocks are visible. For a fixed 10.24 µm field, s2 at 128³ and s1 at 256³ represent the same space. Doubling resolution in three dimensions multiplies sample count by eight.

## Methods

- **Packed GN** converts the uint16 crop to float32 and finds label IDs and padded boxes using the run-based scan. It writes three voxel values per vertex to the position attribute and passes ID and box metadata on points. Geometry Nodes unpacks the samples, constructs a grid, and meshes the padded region for each ID. The XYZ layout models a single RAM range in isolation.
- **zmesh** runs directly on native uint16 samples in XYZ order, closes crop boundaries and requests unsimplified triangles. It combines all labels in NumPy, adjusts for padding and writes one Blender mesh using bulk position, corner, loop start and ID writes. Blender computes the edges. Split to Instances groups vertices by ID and the group ID becomes the instance attribute `oid`. No OBJ, CSV or per-label object creation is involved.
- **Box** in the measurements is the earlier unpacked GN test fixture, one float attribute per vertex. It is included to show the cost of the different input representations. The comparisons below use packed GN.

## What was measured

One fresh process per level, channel and method on an Apple M1 Pro with 32 GiB RAM, bpy 5.2.0, nodebpy 530.0.3 and zmesh 1.15.0. The input and a mirrored copy are resident before timing. A warm-up creates the first result. Five timed updates alternate the crop orientation. Reported times are medians, so the component medians may not sum to the median total.

- **Preparation** includes either conversion and bounding boxes or zmesh generation and triangle assembly.
- **Write** includes rebuilding or updating the Blender input meshes, including edge creation for zmesh.
- **Evaluation** runs the dependency graph through the evaluated instance output. Total spans all three phases. It excludes network and disk I/O, building the node tree, validation, materials and viewport rendering.
- **Peak increase** is the increase in process peak resident memory (MiB) above the high-water mark after importing dependencies, loading the crop and setting up the tree. It includes the warm-up and all updates. The CSV also records the absolute peak and baseline. This is a process-level observation, not an allocation trace or the persistent RAM cost. The Blender scene and worker pool used by production streaming are outside this experiment.

Instance IDs are checked against the nonzero IDs in the source. After timing, a separate modifier realizes the final output to check vertex IDs and per-label bounds against the input within 0.51 voxel. Both methods return one instance per label, including disconnected pieces. Surface placement and topology can differ. Blender's grid mesher and zmesh produce different polygon counts, so the counts are descriptive only.

## Paired results

| Level | Channel | IDs | GN total (ms) | zmesh total (ms) | GN peak increase (MiB) | zmesh peak increase (MiB) |
|---|---|---:|---:|---:|---:|---:|
| s0 | Chromosomes | 14 | 47.55 | 27.43 | 153.09 | 83.3 |
| s0 | Nuclear Channels | 0 | 6.25 | 7.44 | 67.3 | 18.03 |
| s0 | Nucleoli | 0 | 5.9 | 7.41 | 67.39 | 17.95 |
| s0 | Nucleus | 19 | 65.73 | 64.25 | 190.14 | 206.19 |
| s0 | Reticulated Network Crystals | 2 | 54.92 | 26.27 | 193.42 | 72.27 |
| s0 | Starch | 1 | 62.21 | 60.96 | 197.19 | 181.53 |
| s2 | Chromosomes | 186 | 97.83 | 107.93 | 267.81 | 210.86 |
| s2 | Nuclear Channels | 15 | 33.33 | 11.14 | 125.33 | 25.94 |
| s2 | Nucleoli | 9 | 27.69 | 10.7 | 136.33 | 35.11 |
| s2 | Nucleus | 27 | 85.65 | 122.91 | 241.47 | 304.62 |
| s2 | Reticulated Network Crystals | 39 | 79.73 | 64.12 | 194.36 | 209.41 |
| s2 | Starch | 47 | 85.82 | 76.81 | 191.17 | 215.25 |
| s1 | Chromosomes | 186 | 384.04 | 520.44 | 769.83 | 574.28 |
| s1 | Nuclear Channels | 15 | 190.94 | 114.27 | 493.39 | 72.95 |
| s1 | Nucleoli | 10 | 184.33 | 116.54 | 500.73 | 79.38 |
| s1 | Nucleus | 208 | 539.19 | 1232.03 | 968.75 | 1151.84 |
| s1 | Reticulated Network Crystals | 39 | 430.14 | 394.16 | 776.86 | 604.41 |
| s1 | Starch | 47 | 420.4 | 432.21 | 772.08 | 651.47 |
| s4 | Chromosomes | 220 | 71.38 | 14.34 | 173.48 | 22.92 |
| s4 | Nuclear Channels | 15 | 15.73 | 2.4 | 55.23 | 7.28 |
| s4 | Nucleoli | 11 | 13.5 | 2.55 | 51.38 | 7.3 |
| s4 | Nucleus | 2 | 10.84 | 5.74 | 46.23 | 16.69 |
| s4 | Reticulated Network Crystals | 66 | 44.7 | 11.26 | 94.05 | 34.67 |
| s4 | Starch | 89 | 55.46 | 12.65 | 109.03 | 30.61 |
| s3 | Chromosomes | 223 | 94.88 | 49.31 | 313.25 | 85.97 |
| s3 | Nuclear Channels | 19 | 52.15 | 15.55 | 143.69 | 44.56 |
| s3 | Nucleoli | 11 | 49.77 | 15.84 | 150.44 | 46.59 |
| s3 | Nucleus | 6 | 60.88 | 37.54 | 153.19 | 84.34 |
| s3 | Reticulated Network Crystals | 96 | 116.66 | 77.93 | 235.12 | 204.5 |
| s3 | Starch | 99 | 102.82 | 54.83 | 217.11 | 135.7 |

## Decision

For this specimen at the default whole-view levels, zmesh was faster and had a lower peak increase on every channel. Across all 28 nonempty channel/region pairs it was faster in 23. Treat close results as ties. The s1 nucleus crop shows why the choice may change at larger sizes. zmesh took 1,232 ms including preparation, topology writes and splitting, versus 539 ms for packed GN.

The direct path calls `Mesher.mesh` once for all labels. The installed zmesh API still retrieves the resulting arrays per ID via `get`. A single bulk Blender mesh write and Split to Instances avoid a Blender object creation loop. These are geometry instances with integer IDs, not separate Outliner objects. A single foreground isosurface would lose internal boundaries where two labels touch.

## Reproduce

Use the project's Python environment on macOS or Linux. The download command populates a local directory with the selected uint16 arrays. Use an empty directory for a fresh download. The second command runs the isolated measurements. A single case can be run with the third command.

```sh
python design/python_api/labelmask_zmesh.py /tmp/dino-labels --fetch
python design/python_api/labelmask_zmesh.py /tmp/dino-labels > /tmp/labelmask-results.csv
python design/python_api/labelmask_zmesh.py /tmp/dino-labels --case s3 1 zmesh
```
