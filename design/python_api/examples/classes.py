"""Lay out label instances with a numeric CSV lookup, one row per dense oid."""
import csv
from nodebpy import TreeBuilder, geometry as g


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
