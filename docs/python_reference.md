# Python API reference

Use the [import for your installation](python_running.md#which-import-do-i-use). All examples use `micn` as the module name. For worked examples see the [scripting guide](python_api.md) and [complete scripts](python_examples.md).

- Start with `micn.open(path)`, `micn.add_image(array)` or `micn.add_labels(array)`. For more control, construct a model and call `micn.load(model)`.
- Use `micn.Dataset()` for an empty dataset and `micn.Dataset.from_holder(obj)` for a live one. Apply a configuration with `ds.update(model)`.
- Open a graph with `with ds.volume() as volume`, `with ds.volume("Signal") as volume` or `with ds.mesh("Annotations") as mesh`. Use `obj.channels[name]` to access one visualization channel and `obj.bundle_socket` to wire the entire Geometry Nodes bundle. `ChannelT` is `VolumeChannel` or `MeshChannel` according to the object.
- Read a typed import directly with `ds.volume.sources["DNA"]` or resolve a channel’s current import with `channel.import_node`. Use `.node` for raw Blender access. See the [node reference](node_reference.md) for typed inputs and outputs.

{{ python_reference() }}
