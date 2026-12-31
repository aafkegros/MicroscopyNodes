"""Shared mypy and Pyright contracts. Both checks reject unused ignores on invalid calls."""
from typing import TYPE_CHECKING, assert_type

if TYPE_CHECKING:
    import numpy as np
    from cmap import ColorLike, Colormap, ColormapLike
    import bl_ext.blender_org.microscopynodes as extension
    import microscopynodes as micn
    from microscopynodes.nodes import geometry as mg
    from microscopynodes.nodes import shader as ms
    from nodebpy.builder import BooleanSocket, BundleSocket, FloatSocket, FloatSocketGrid, GeometrySocket, MenuSocket, ShaderSocket

    def linked_menu(output: MenuSocket) -> None:
        mg.ImportMicroscopyVolume(scale_mode=output)

    assert_type(mg.ScaleGrid().o.geometry, GeometrySocket)
    assert_type(mg.Crosshatch().i.size, FloatSocket)
    mg.MaskGrid(with_="Grid")
    mg.MaskMesh(with_="Grid")  # type: ignore[arg-type]
    mg.ProjectGridToMesh(direction="Both")
    mg.ProjectGridToMesh(direction="Inside")  # type: ignore[arg-type]
    mg.ScaleBarRigid(unit="µm")
    mg.ScaleBarRigid(unit="Scene Unit")
    mg.ScaleBarRigid(unit="um")  # type: ignore[arg-type]
    mg.TimeAnnotation(input_unit="frame", output_unit="s")
    mg.TimeAnnotation(output_unit="seconds")  # type: ignore[arg-type]
    mg.ImportMicroscopyVolume(source="In RAM", scale_mode="Multiscale")
    mg.ImportMicroscopyVolume(source="IN_RAM")  # type: ignore[arg-type]
    mg.SampleGridOnMesh(sampling="Triquadratic")
    mg.SplitToSubvolumes(sampling="Linear")  # type: ignore[arg-type]
    ms.ElementWiseCompare(operation="GREATER_THAN")
    ms.ElementWiseCompare(operation="INVALID")  # type: ignore[arg-type]
    ms.VolumeAlpha(alpha_mode="Constant Alpha")
    ms.VolumeAlpha(alpha_mode="Constant")  # type: ignore[arg-type]
    alpha = ms.VolumeAlpha()
    assert_type(alpha.o.alpha, FloatSocket)
    shading = ms.MicroscopyShading(alpha=alpha.o.alpha)
    assert_type(shading.o.shader, ShaderSocket)
    combined = ms.AddShaders(count=2, shaders=[shading.o.shader])
    assert_type(combined.i[0], ShaderSocket)
    assert_type(combined.o.shader, ShaderSocket)

    path = ms.volume_shader(alpha.o.alpha, colormap="coolwarm", contrast_limits=[(0., 0.), (.5, .6), (1., 1.)])
    assert_type(path, ms.VolumeShaderNodes)
    assert_type(path.contrast.o.alpha, FloatSocket)
    assert_type(path.shader, ShaderSocket)
    surface_path = ms.mesh_shader(alpha.o.alpha, emission=False)
    assert_type(surface_path, ms.MeshShaderNodes)
    assert_type(surface_path.shader, ShaderSocket)
    ms.set_histogram(ms.draw_histogram([0, 1, 0]), [1, 2, 1])

    ds = micn.Dataset("example.zarr", emission=False, resolution="dynamic")
    with extension.Dataset().multichannel("Cells") as cells:
        assert_type(cells, micn.MultiChannelObject)
        signal = cells.import_grid("image.tif")
        assert_type(signal.o.grid, FloatSocketGrid)
        assert_type(extension.nodes.geometry.MaskGrid(grid=signal.o.grid).o.inside_mask, FloatSocketGrid)
        assert_type(extension.recipes.surface(cells, "image.tif").shader, micn.MeshBranch)
    image = np.zeros((2, 4, 4, 4))
    assert_type(micn.add_image(image, channel_axis=0, emission=[None, False]), micn.Dataset)
    assert_type(micn.add_labels(image.astype("uint16"), channel_axis=0, emission=False), micn.Dataset)
    assert_type(micn.Dataset(
        image, axes_order="czyx", colormap=["cyan", None], emission=[False, None],
        volume=[None, False], surface=[False, True], iso_threshold=[None, .4], opacity=[None, .5],
        contrast_limits=[(0., 1.), None],
    ), micn.Dataset)
    assert_type(micn.DatasetModel.from_array(
        image, axes_order="czyx", labelmask=[None, True], cache_option="TEMPORARY",
    ), micn.DatasetModel)
    recipe = micn.DatasetModel.from_file("example.zarr", volume=False, surface=True, iso_threshold=.5)
    assert_type(micn.Dataset(recipe), micn.Dataset)
    assert_type(micn.Dataset(channels=recipe.channels, name="Cells"), micn.Dataset)
    micn.Dataset("example.zarr", "Cells")  # type: ignore[call-overload]

    micn.SceneModel(output_scale="MICROMETER_SCALE", import_transform="XY_CENTER")
    micn.SceneModel(output_scale=1., import_transform="CENTER")  # type: ignore[arg-type]
    micn.add_labels(image, cache_option="IN_RAM")
    micn.DatasetModel.from_labels(image, cache_option="IN_RAM")
    ds.scene.import_scale = "MICROMETER_SCALE"
    ds.scene.import_scale = "invalid"  # type: ignore[assignment]
    assert_type(ds.volume.exists, bool)
    with micn.Dataset().volume() as volume:
        assert_type(volume, micn.MultiChannelObject)
        assert_type(volume.dataset, micn.Dataset)
    with ds.multichannel("Fluorescence") as fluorescence:
        assert_type(fluorescence, micn.MultiChannelObject)
    with ds.multichannel("Annotations") as annotations:
        assert_type(annotations, micn.MultiChannelObject)
        assert_type(annotations.local_name, str)
    assert_type(ds.objects["Annotations"], micn.MultiChannelObject)
    with ds.surface() as surface:
        assert_type(surface, micn.MultiChannelObject)
    with ds.labelmask() as labels:
        assert_type(labels, micn.MultiChannelObject)
    assert_type(micn.SourceModel.from_file("example.zarr", channel=2), micn.SourceModel)
    model = micn.DatasetModel.from_file("example.zarr")
    assert_type(model.channels[0], micn.ChannelModel)
    assert_type(model.sources["DNA"], micn.SourceModel)
    viz = micn.ChannelVizModel()
    with ds.volume() as volume:
        assert_type(micn.recipes.volume(volume, model.sources["DNA"]), micn.VolumeChannel)
        assert_type(micn.recipes.surface(volume, "signal.tif", iso_threshold=.4), micn.MeshChannel)
        assert_type(micn.recipes.labelmask(volume, np.ones((3, 4, 5))), micn.MeshChannel)
        assert_type(volume.import_labelmask("labels.tif"), mg.ImportMicroscopyMeshes)
        volume.import_labelmask("labels.tif", cache_option="IN_RAM", mesher="openvdb", adaptivity=.3)
        volume.import_labelmask("labels.tif", mesher="invalid")  # type: ignore[arg-type]
        label_data = image.astype("uint16")
        dna_source = model.sources["DNA"]
        assert_type(micn.recipes.volume(volume, "signal.tif", channel=1), micn.VolumeChannel)
        assert_type(micn.recipes.volume(volume, image, affine=np.eye(4)), micn.VolumeChannel)
        assert_type(micn.recipes.surface(volume, dna_source, iso_threshold=.5), micn.MeshChannel)
        assert_type(micn.recipes.surface(volume, image, scale=(1., .2, .2)), micn.MeshChannel)
        assert_type(micn.recipes.labelmask(volume, "labels.tif", resolution=1), micn.MeshChannel)
        assert_type(micn.recipes.labelmask(volume, dna_source, mesh_resolution=2), micn.MeshChannel)
        assert_type(micn.recipes.labelmask(volume, label_data, pixel_size=.5), micn.MeshChannel)
        micn.recipes.volume(volume, dna_source, channel=0)  # type: ignore[call-overload]
        micn.recipes.surface(volume, "signal.tif", pixel_size=2.)  # type: ignore[call-overload]
        micn.recipes.labelmask(volume, "labels.tif", affine=np.eye(4))  # type: ignore[call-overload]
        micn.recipes.volume(volume, image, pixel_size=1., affine=np.eye(4))  # type: ignore[call-overload]
        micn.recipes.surface(volume, image, affine=np.eye(4), translate=(0., 0.))  # type: ignore[call-overload]
        micn.recipes.surface(volume, image, resolution=1)  # type: ignore[call-overload]
        micn.recipes.labelmask(volume, label_data, resolution="dynamic")
        micn.recipes.labelmask(volume, image, cache_option="IN_RAM", mesher="zmesh", reduction_factor=5, max_error=1.)
        volume.import_grid(model.sources["DNA"])
        volume.import_grid(model.channels[0])  # type: ignore[call-overload]
    assert_type(viz.volume_shader, micn.VolumeShader)
    assert_type(viz.mesh_shader, micn.MeshShader)
    assert_type(micn.Dataset.from_holder(ds.holder.object), micn.Dataset)
    dna = ds.volume.channels["DNA"]
    assert isinstance(dna, micn.VolumeChannel)
    target = dna.import_node
    assert_type(target, mg.ImportMicroscopyVolume | None)
    assert_type(ds.surface.channels["DNA"].import_node, mg.ImportMicroscopyVolume | mg.ImportMicroscopyMeshes | None)
    ds.update(model, update_data=False)
    if target is not None:
        assert_type(target.o.grid, FloatSocketGrid)
        assert_type(target.update_source(model.sources["DNA"]), mg.ImportMicroscopyVolume)
        target.update_affine(model.sources["DNA"].affine)
    source = ds.volume.sources["DNA"]
    assert_type(source, mg.ImportMicroscopyVolume | mg.ImportMicroscopyMeshes)
    if isinstance(source, mg.ImportMicroscopyVolume):
        assert_type(source.o.grid, FloatSocketGrid)
        assert_type(source.update_storage(resolution=None), mg.ImportMicroscopyVolume)
    else:
        assert_type(source.o.geometry, GeometrySocket)
        assert_type(source.update_storage(resolution=None), mg.ImportMicroscopyMeshes)
    assert_type(source.path, str)
    assert_type(source.affine, np.ndarray)
    assert_type(source.i.affine_xt, FloatSocket)
    assert_type(ds.volume.bundle_socket, BundleSocket)
    output = ds.volume.channels["DNA"]
    assert_type(output, micn.VolumeChannel | micn.MeshChannel)
    assert_type(output.shader, micn.VolumeBranch | micn.MeshBranch)
    if isinstance(output, micn.MeshChannel):
        assert_type(output.mesh, GeometrySocket)
        with output.shader.edit() as mesh_branch:
            assert_type(mesh_branch.output, ShaderSocket)
    assert isinstance(output, micn.VolumeChannel)
    assert_type(output.shader, micn.VolumeBranch)
    gradient: ColormapLike = [(0., "blue"), (.25, "white"), (1., "red")]
    output.shader.colormap = gradient
    assert_type(output.shader.colormap, Colormap)
    micn.VolumeShader(colormap=["blue", "white"])
    stops: dict[float, ColorLike] = {0.: "red", 1.: "black"}
    micn.MeshShader(colormap=stops)
    micn.Dataset(image, axes_order="czyx", colormap=[stops, ["black", "cyan"]],
                 contrast_limits=[[(0., 0.), (.5, .2), (1., 1.)], (0., .9)])
    micn.Dataset(image, axes_order="czyx", colormap=Colormap(gradient))
    outline = ds.surface.channels["DNA"]
    assert isinstance(outline, micn.MeshChannel)
    assert_type(outline.shader, micn.MeshBranch)
    assert_type(ds.surface.channels["DNA"].shader.emission, bool)
    assert_type(ds.labelmask.channels["Labels"], micn.VolumeChannel | micn.MeshChannel)
    with output.shader.edit() as branch:
        assert_type(branch.intensity, FloatSocket)
        assert_type(branch.contrast_input, FloatSocket)
        assert_type(branch.output, ShaderSocket)

    with ds.volume.edit() as volume:
        assert_type(volume, micn.MultiChannelObject)
        imported = volume.import_grid("image.tif", channel=1, name="Signal", resolution="dynamic")
        assert_type(volume.import_grid(np.ones((4, 5)), scale=(.2, .5), resolution=0), mg.ImportMicroscopyVolume)
        volume.import_grid(source)  # type: ignore[call-overload]
        volume.import_grid("image.tif", pixel_size=2)  # type: ignore[call-overload]
        assert_type(imported, mg.ImportMicroscopyVolume)
        assert_type(imported.is_bound, bool)
        assert_type(imported.is_ram, bool)
        assert_type(imported.applied_settings.channel, int)
        assert_type(imported.requested_settings.path, str)
        assert_type(imported.apply_settings(), mg.ImportMicroscopyVolume)
        cached = volume.import_grid("image.tif", cache_option="PATH", cache_path="/tmp", resolution=0)
        cached.update_storage(cache_option="FILE")  # type: ignore[arg-type]
        cached.update_storage(resolution="auto")  # type: ignore[arg-type]
        assert_type(cached.cache_path, str | None)
        assert_type(cached.update_storage(cache_option="IN_RAM", resolution=None), mg.ImportMicroscopyVolume)
        assert_type(imported.i.include, BooleanSocket)
        assert_type(output.expose_input("Include", imported.i.include), micn.ChannelInput)
        assert_type(output.inputs["Include"], micn.ChannelInput)
        volume.sort_channel_inputs()
        assert_type(imported.o.volume, GeometrySocket)
        assert_type(imported.o.grid, FloatSocketGrid)
        mask = mg.MaskGrid(grid=imported.o.grid)
        assert_type(mask.o.inside_mask, FloatSocketGrid)
        assert_type(mask.o.outside_mask, FloatSocketGrid)
        projected = mg.ProjectGridToMesh(grid=mask.o.inside_mask)
        assert_type(projected.o.mesh, GeometrySocket)
        assert_type(volume.add_channel("Signal", grid=imported.o.grid), micn.VolumeChannel)
        assert_type(surface.add_channel("Cells", mesh=projected.o.mesh), micn.MeshChannel)
        assert_type(volume.add_channel("Outline", mesh=projected.o.mesh), micn.MeshChannel)
        volume.add_channel("Bad", mesh=projected.o.mesh, shader=micn.VolumeShader())  # type: ignore[call-overload]
        micn.recipes.surface(volume, "signal.tif", iso_threshold="high")  # type: ignore[call-overload]
        micn.recipes.volume(volume, "signal.tif", shader=micn.MeshShader())  # type: ignore[call-overload]
        volume.read_grid(source)  # type: ignore[arg-type]
        volume.import_grid(output)  # type: ignore[call-overload]

    output.shader.copy().edit()  # type: ignore[attr-defined]
    micn.add_image(micn.SourceModel.from_file("example.zarr").data, channel_axis="first")  # type: ignore[arg-type]
    micn.Dataset(ds)  # type: ignore[call-overload]

    imported.update_source(source)  # type: ignore[call-overload]
    imported.update_source("image.tif", pixel_size=2)  # type: ignore[call-overload]
    imported.update_source(model.sources["DNA"], channel=0)  # type: ignore[call-overload]
    assert_type(imported.update_source("image.tif", channel=1), mg.ImportMicroscopyVolume)
    assert_type(imported.update_source(np.ones((4, 5)), scale=(.2, .5)), mg.ImportMicroscopyVolume)
    output.source  # type: ignore[attr-defined]
    assert_type(imported.update_source(model.sources["DNA"]), mg.ImportMicroscopyVolume)
    imported.update_affine(model.sources["DNA"].affine)
