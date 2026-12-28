"""Evaluate the camera or viewport projection once per scene refresh."""
import bpy

from ..ui.preferences import addon_preferences


def _camera_projection(scene, depsgraph):
    """Map world coordinates to the evaluated camera clip space."""
    if scene.camera is None:
        raise ValueError("Camera culling needs an active scene camera")
    cam = scene.camera.evaluated_get(depsgraph)
    if cam.data.type not in {"PERSP", "ORTHO"}:
        raise ValueError("Use a perspective or orthographic camera for culling")
    render = scene.render
    projection = cam.calc_matrix_camera(
        depsgraph, x=render.resolution_x, y=render.resolution_y,
        scale_x=render.pixel_aspect_x, scale_y=render.pixel_aspect_y,
    )
    return projection @ cam.matrix_world.normalized().inverted()


def _viewport_projection(window):
    """Use the largest 3D View in this window, even when called from a Text Editor."""
    if bpy.app.background or window is None or window.screen is None:
        return None
    areas = [a for a in window.screen.areas if a.type == "VIEW_3D"]
    if not areas:
        return None
    area = max(areas, key=lambda a: a.width * a.height)
    space = area.spaces.active
    views = space.region_quadviews or [space.region_3d]
    view = views[-1]  # The navigable perspective pane in quad view.
    return view.perspective_matrix if view else None


def scene_view(scene, window, render_graph=None):
    """Evaluate one world projection for the scene. None means full viewport extent."""
    deps = render_graph if render_graph is not None else bpy.context.evaluated_depsgraph_get()
    culling = addon_preferences().ram_view
    if culling == "CAMERA" or (culling == "AUTO" and render_graph is not None):
        return deps, _camera_projection(scene, deps)
    return deps, _viewport_projection(window) if culling == "AUTO" else None
