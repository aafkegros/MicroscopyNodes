"""Standalone nodebpy group. CSV headers are track_id,t,z,y,x in voxel units."""
from pathlib import Path
import tempfile
import bpy
from nodebpy import TreeBuilder, geometry as g


CSV_PATH = ""  # Leave blank to use the example rows below.


def track_group(csv_path: str, radius: float = 0.05):
    """Use a separate object in holder space. Wire Time to the data time point."""
    with TreeBuilder.geometry("Tracks to current time", arrange="simple") as tree:
        time = tree.inputs.integer("Time")
        spacing = tree.inputs.vector("XYZ spacing", default_value=(1, 1, 1))
        offset = tree.inputs.vector("XYZ offset", default_value=(0, 0, 0))
        points = g.ImportCSV(path=csv_path, delimiter=",").o.point_cloud
        ids = g.NamedAttribute.integer(name="track_id").o.attribute
        t = g.NamedAttribute.integer(name="t").o.attribute
        keep = g.DeleteGeometry.point(
            geometry=points, selection=g.Compare.integer.greater_than(t, time).o.result,
        ).o.geometry
        x, y, z = [g.NamedAttribute.float(name=axis).o.attribute for axis in "xyz"]
        xyz = g.CombineXYZ(x=x, y=y, z=z).o.vector
        placed = g.SetPosition(geometry=keep, position=xyz * spacing + offset).o.geometry
        curves = g.PointsToCurves(points=placed, curve_group_id=ids, weight=t).o.curves
        circle = g.CurveCircle.radius(resolution=8, radius=radius).o.curve
        tubes = g.CurveToMesh(curve=curves, profile_curve=circle, fill_caps=True)
        tubes.o.mesh >> tree.outputs.geometry("Tracks")
    return tree.tree


if __name__ == "__main__":
    if not CSV_PATH:
        path = Path(tempfile.mkdtemp(dir=bpy.app.tempdir)) / "tracks.csv"
        path.write_text("""track_id,t,z,y,x
1,0,2.0,1.0,0.0
1,1,2.0,1.0,1.0
1,2,2.0,2.0,2.0
2,0,0.0,4.0,4.0
2,1,1.0,4.0,4.0
2,2,2.0,4.0,4.0
""", encoding="utf-8")
        CSV_PATH = str(path)
    obj = bpy.data.objects.new("Tracks", bpy.data.meshes.new("Tracks"))
    bpy.context.scene.collection.objects.link(obj)
    modifier = obj.modifiers.new("Track history", "NODES")
    group = track_group(CSV_PATH)
    modifier.node_group = group
    time_input = getattr(modifier.properties.inputs, group.interface.items_tree["Time"].identifier)
    # CSV time starts at zero. Frame 1 corresponds to time 0.
    time_input.driver_add("value").driver.expression = "max(0, frame - 1)"
    bpy.context.scene.frame_set(3)
