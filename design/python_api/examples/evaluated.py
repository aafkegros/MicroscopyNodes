"""Read evaluated Blender geometry without relying on the import model."""
from collections import defaultdict

import bpy
import microscopynodes as micn
import numpy as np


def object_means(obj: bpy.types.Object, *, ids: str = "oid", signal: str = "signal_mean"):
    """Mean over finite mesh vertices in each object at the current frame."""
    graph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(graph)
    mesh = evaluated.to_mesh(preserve_all_data_layers=True, depsgraph=graph)
    if mesh is None:
        raise ValueError("Expected a realized mesh")
    try:
        labels, values = mesh.attributes.get(ids), mesh.attributes.get(signal)
        for attr, kind, name in [(labels, "INT", ids), (values, "FLOAT", signal)]:
            if attr is None or attr.domain != "POINT" or attr.data_type != kind:
                raise ValueError(f"Expected {kind} point attribute {name!r}")
        groups: dict[int, list[float]] = defaultdict(list)
        for label, sample in zip(labels.data, values.data):
            if np.isfinite(sample.value):
                groups[label.value].append(sample.value)
        return {key: float(np.mean(samples)) for key, samples in groups.items()}
    finally:
        evaluated.to_mesh_clear()


def frame_volume(ds: micn.Dataset) -> bpy.types.Object:
    """Frame the middle 96% of a dedicated surface's vertices from world +Z."""
    scene = bpy.context.scene
    obj = ds.surface.object
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    if mesh is None:
        raise ValueError("Expected a realized surface")
    try:
        if not mesh.vertices:
            raise ValueError("Empty surface. Check threshold, frame and inclusion.")
        xyz = np.array([tuple(evaluated.matrix_world @ v.co) for v in mesh.vertices])
    finally:
        evaluated.to_mesh_clear()
    low, high = np.quantile(xyz, [0.02, 0.98], axis=0)
    center = (low + high) / 2
    width, height, _ = high - low
    render = scene.render
    aspect = render.resolution_x * render.pixel_aspect_x / (render.resolution_y * render.pixel_aspect_y)
    span = 1.15 * max(width, height * aspect)
    if span <= 0:
        raise ValueError("Surface has no projected extent")
    depth = max(span, float(np.ptp(xyz[:, 2])))
    camera = bpy.data.objects.new("Bulk view", bpy.data.cameras.new("Bulk view"))
    scene.collection.objects.link(camera)
    camera.data.type = "ORTHO"
    camera.data.sensor_fit = "HORIZONTAL"
    camera.data.ortho_scale = span
    camera.location = (center[0], center[1], xyz[:, 2].max() + depth)
    camera.data.clip_start = depth / 1000
    camera.data.clip_end = 3 * depth
    scene.camera = camera
    obj.hide_render = True
    obj.hide_set(True)
    return camera
