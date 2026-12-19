"""Run mypy with --warn-unused-ignores to verify these calls stay invalid."""
from typing import TYPE_CHECKING, assert_type

if TYPE_CHECKING:
    import microscopynodes as micn

    ds = micn.open("example.zarr")
    from microscopynodes.scene import MeshEdit, SurfaceEdit, VolumeEdit

    assert_type(ds.volume.exists, bool)
    with micn.Dataset().volume() as volume:
        assert_type(volume, VolumeEdit)
        assert_type(volume.dataset, micn.Dataset)
    with ds.surface() as surface:
        assert_type(surface, SurfaceEdit)
    with ds.labelmask() as labels:
        assert_type(labels, MeshEdit)
    assert_type(micn.Source("example.zarr", channel=2), micn.SourceModel)
    source = ds.sources["DNA"]
    output = ds.volume.bundle["DNA"]

    with ds.volume.edit() as volume:
        assert_type(volume, VolumeEdit)
        volume.read_grid(source)  # type: ignore[arg-type]
        volume.import_grid(output)  # type: ignore[arg-type]

    output.shader.copy().edit()  # type: ignore[attr-defined]
    micn.add_image(source.data.data, channel_axis="first")  # type: ignore[arg-type]
    micn.load(ds)  # type: ignore[arg-type]
