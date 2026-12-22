# Measurements and animation

A loaded dataset gives you access to the Blender objects in the scene. The holder moves the entire dataset. Each child has its own geometry and material.

## Rotate a dataset

With a loaded `ds`, insert two keyframes on the holder’s Z rotation. Press ++space++ in the 3D Viewport to play the animation.

```python
import bpy
from math import pi

holder = ds.holder.object
holder.keyframe_insert(data_path="rotation_euler", index=2, frame=1)
holder.rotation_euler.z += pi / 2
holder.keyframe_insert(data_path="rotation_euler", index=2, frame=60)
bpy.context.scene.frame_set(1)
```

The [camera and holder script](python_examples.md#camera-and-holder-animation) sets up an orthographic camera using the dataset bounds. If the image contains a lot of empty space, you can instead [frame the visible surface](python_examples.md#measure-two-objects-and-frame-the-volume) and hide it before rendering the volume.

## Read projected values

After [projecting a signal](python_geometry.md#project-a-signal-onto-a-surface), read the evaluated mesh to include the Geometry Nodes result at the current frame. The following prints the mean of the finite values across all vertices.

```python
import bpy
import numpy as np

graph = bpy.context.evaluated_depsgraph_get()
obj = ds.surface.object.evaluated_get(graph)
mesh = obj.to_mesh(preserve_all_data_layers=True, depsgraph=graph)
try:
    signal = mesh.attributes["signal_mean"]
    values = np.array([sample.value for sample in signal.data])
    finite = values[np.isfinite(values)]
    if finite.size:
        print(finite.mean())
finally:
    obj.to_mesh_clear()
```

The [per-object example](python_examples.md#measure-two-objects-and-frame-the-volume) adds an integer `oid` to each vertex using **Mesh Island** and groups values by that ID. Island indices can change between frames. Each vertex counts equally, so changing the mesh density can change the mean.

## Tracks and classes from CSV

[Animated tracks](python_examples.md#animated-tracks) reads `track_id,t,z,y,x` in voxel coordinates. Set the XYZ spacing and offset to align the curves with the image. At each frame the node tree keeps points up to the current time and connects them by track ID.

[Arrange instances by class](python_examples.md#arrange-instances-by-class) uses a numeric lookup table to move label instances before realization. The row index is the object ID, so supply one row per ID in order, starting at zero. Both scripts include sample rows to try before setting your own CSV path.
