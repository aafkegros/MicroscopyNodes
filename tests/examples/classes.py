"""Lay out label instances with a numeric CSV lookup, one row per dense oid."""
from pathlib import Path
import tempfile
import bpy
import csv
from nodebpy import TreeBuilder, geometry as g


CSV_PATH = ""  # Leave blank to use the example rows below.


def class_layout(csv_path: str, *, spacing: float = 10.0):
    """X is class, Y is rank within a class and Z is layer. Include row zero."""
    with open(csv_path, newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    if not rows or any(int(row["oid"]) != i for i, row in enumerate(rows)):
        raise ValueError("Provide one row per oid in order, starting at zero")
    with TreeBuilder.geometry("Arrange labels by class", arrange="simple") as tree:
        objects = tree.inputs.geometry("Instances")
        lookup = g.ImportCSV(path=csv_path, delimiter=",").o.point_cloud
        oid = g.NamedAttribute.integer(name="oid").o.attribute

        def column(name: str):
            return g.SampleIndex.point.integer(
                geometry=lookup, value=g.NamedAttribute.integer(name=name).o.attribute,
                index=oid, clamp=False,
            ).o.value

        target = g.CombineXYZ(x=column("class_id"), y=column("rank"), z=column("layer")).o.vector
        moved = g.TranslateInstances(
            instances=objects, selection=g.Compare.integer.equal(column("oid"), oid).o.result,
            translation=target * spacing - g.Position().o.position, local_space=False,
        ).o.instances
        moved >> tree.outputs.geometry("Arranged")
    return tree.tree


if __name__ == "__main__":
    if not CSV_PATH:
        path = Path(tempfile.mkdtemp(dir=bpy.app.tempdir)) / "classes.csv"
        path.write_text("""oid,class_id,rank,layer
0,0,0,0
1,1,0,0
2,1,1,0
3,2,0,0
4,1,0,1
""", encoding="utf-8")
        CSV_PATH = str(path)
    # Give four sample cubes the same integer IDs as the CSV rows.
    group = class_layout(CSV_PATH, spacing=2.)
    with TreeBuilder.geometry("Class layout example", arrange="simple") as tree:
        points = g.Points(count=4).o.points
        cubes = g.InstanceOnPoints(points=points, instance=g.Cube().o.mesh).o.instances
        labeled = g.StoreNamedAttribute.instance.integer(
            geometry=cubes, name="oid", value=g.Index().o.index + 1,
        )
        arrange = g.Group()
        arrange.node.node_tree = group
        tree.link(labeled.o.geometry, arrange.node.inputs["Instances"])
        tree.link(arrange.node.outputs["Arranged"], tree.outputs.geometry("Objects"))
    obj = bpy.data.objects.new("Sorted labels", bpy.data.meshes.new("Labels"))
    bpy.context.scene.collection.objects.link(obj)
    obj.modifiers.new("Layout", "NODES").node_group = tree.tree
