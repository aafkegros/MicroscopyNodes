"""Standalone nodebpy group. CSV headers are track_id,t,z,y,x in voxel units."""
from nodebpy import TreeBuilder, geometry as g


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
