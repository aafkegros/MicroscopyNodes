# Geometry Nodes label meshing prototype

[Standalone experiment](labelmask_gn.py) using bpy 5.2.0 and nodebpy 530.0.3 on an Apple M1 Pro with 10 CPU cores and 32 GiB RAM. It imports no Microscopy Nodes code.

## Two ways to mesh the same labels

Both node groups take a float grid and one vertex per nonzero label. A For Each Element zone reads the integer `oid` from the vertex, compares the samples to that ID with a tolerance of 0.25, and passes the binary float grid to Grid to Mesh at threshold 0.5. Each result becomes an instance tagged with the original ID.

- **Full grid** uses NumPy to find the distinct IDs and compares the entire grid once per ID.
- **Bounding boxes** finds the start and end of constant runs along X in each row. It groups the nonzero runs by ID and reduces their endpoints to XYZ minima and maxima. This discovers the IDs and their boxes together, without allocating a table indexed by the largest ID. The timed preparation includes both tasks and one voxel of padding on every side.

The second group reads `lower` and `size` from each label vertex. Cube Grid Topology starts at the padded lower index. Sample Grid Index reads only those voxels without interpolation. Field to Grid builds the mask and Set Grid Transform restores the original grid transform. Padding allows the surface to close. Overlapping boxes are fine because each loop iteration compares only against its own ID.

## Measurements

Each case starts a fresh process. One warm-up is followed by five updates alternating the source between two positions one voxel apart. Times are medians in milliseconds. **Total** measures label preparation, writing both the voxel and label attributes to Blender, and evaluating the dependency graph. Evaluation includes building the dense source grid, meshing, converting instances to points and realizing geometry for validation. Each column has its own median, so the component medians may not sum to the total.

The test uses synthetic float32 samples with exactly representable IDs, a single voxel attribute and a fixed count of labels per case. It excludes file reads, holder packing, materials, viewport drawing and Python validation. The figures below replace the earlier evaluation-only timings with paired runs using identical input and timing boundaries.

**Speedup** is full total divided by box total. Values above 1 favor bounding boxes. GN denotes Geometry Nodes evaluation.

| Shape | Grid | IDs | Full prep | Box prep | Full GN | Box GN | Full total | Box total | Speedup |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| compact | 32³ | 1 | 0.08 | 0.21 | 1.93 | 2.48 | 2.13 | 2.76 | 0.77× |
| compact | 32³ | 8 | 0.11 | 0.31 | 3.06 | 6.96 | 3.24 | 7.32 | 0.44× |
| compact | 32³ | 64 | 0.13 | 0.51 | 9.29 | 25.54 | 9.48 | 26.10 | 0.36× |
| compact | 32³ | 256 | 0.13 | 0.52 | 34.37 | 55.64 | 34.55 | 56.19 | 0.61× |
| compact | 64³ | 1 | 0.58 | 0.76 | 5.58 | 6.32 | 6.31 | 7.21 | 0.88× |
| compact | 64³ | 8 | 0.90 | 1.17 | 9.40 | 7.64 | 10.60 | 8.96 | 1.18× |
| compact | 64³ | 64 | 0.93 | 2.15 | 26.70 | 54.94 | 27.85 | 57.19 | 0.49× |
| compact | 64³ | 256 | 0.88 | 2.07 | 89.08 | 86.94 | 90.20 | 89.00 | 1.01× |
| compact | 128³ | 1 | 5.25 | 4.44 | 22.11 | 20.39 | 29.03 | 25.24 | 1.15× |
| compact | 128³ | 8 | 7.06 | 5.69 | 40.87 | 24.09 | 48.47 | 30.12 | 1.61× |
| compact | 128³ | 64 | 8.30 | 9.05 | 154.97 | 39.10 | 163.30 | 48.60 | 3.36× |
| compact | 128³ | 256 | 8.18 | 11.06 | 537.79 | 115.17 | 546.56 | 126.61 | 4.32× |
| compact | 256³ | 1 | 33.59 | 23.68 | 146.05 | 140.55 | 183.34 | 168.19 | 1.09× |
| compact | 256³ | 8 | 52.05 | 30.01 | 296.70 | 139.92 | 352.47 | 173.58 | 2.03× |
| compact | 256³ | 64 | 59.31 | 43.39 | 1177.27 | 170.29 | 1239.94 | 217.04 | 5.71× |
| compact | 256³ | 256 | 59.10 | 50.98 | 4056.86 | 193.82 | 4118.82 | 251.89 | 16.35× |
| compact | 128³ | 512 | 9.15 | 16.19 | 1035.34 | 420.50 | 1044.93 | 436.87 | 2.39× |
| scattered | 128³ | 512 | 9.20 | 30.15 | 1024.92 | 952.88 | 1035.59 | 984.19 | 1.05× |

## Interpretation

- For 32³ grids, full-grid comparison won every case. At 64³ the result depended on the number of labels. Creating a separate topology and sampling it per label has a cost even for tiny boxes.
- For compact objects at 256³ with 256 IDs, the boxed method reduced the median total from 4,119 to 252 ms. Finding boxes took 51 ms. The run-based scan can beat a full-array unique pass for large, uniform regions, though its intermediate arrays grow with the number of runs. No peak-memory comparison was made in this paired run.
- For 512 IDs at 128³, splitting each cube into eight widely separated islands reduced the speedup from 2.39× to 1.05×. The scattered case also has twice as many faces. A box can span most of the domain even if its label occupies very few voxels.
- Neither result establishes a universal cutoff. Consider full-grid comparison for small crops and bounding boxes for compact labels on large grids. Test irregular, fragmented biological shapes and the cost of the temporary run arrays before incorporating either into streaming. Float32 ID precision and closing partially visible objects at crop edges are separate concerns.

## Validation and reproduction

The correctness check compares per-ID faces by their vertex coordinates, ignoring ordering. It covers touching IDs (3 and 70001), disconnected regions, anisotropic spacing, labels on both grid boundaries, a single voxel and empty input. Each measured update checks instance and vertex IDs, face count and per-label bounds against the synthetic input.

Run in a Python environment with bpy, NumPy and nodebpy. The CSV columns are shape, method, side length, label count, face count, preparation, attribute writes, evaluation and total.

```sh
python design/python_api/labelmask_gn.py --check
for size in 32 64 128 256; do
    for labels in 1 8 64 256; do
        for method in box full; do
            python design/python_api/labelmask_gn.py --size "$size" --labels "$labels" --method "$method"
        done
    done
done
for shape in compact scattered; do
    for method in box full; do
        python design/python_api/labelmask_gn.py --size 128 --labels 512 --method "$method" --shape "$shape"
    done
done
```
