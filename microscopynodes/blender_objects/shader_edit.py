"""Scoped nodebpy edits to one branch of a live material."""
from contextlib import contextmanager

from nodebpy import TreeBuilder
from nodebpy.builder import ColorSocket, FloatSocket, ShaderSocket


class ShaderEdit:
    """Read upstream sockets and stage mesh shader links inside a branch edit."""

    def __init__(self, branch):
        self._branch = branch
        self._pending = {}

    def _read(self, target, wrapper):
        source = self._pending.get(target)
        if source is None:
            if not target.is_linked:
                raise ValueError(f"{target.name} has no upstream link")
            source = target.links[0].from_socket
        return wrapper(source)

    def _stage(self, target, value):
        source = getattr(value, "socket", None)
        if not source or not source.is_output or source.type != target.type:
            raise TypeError(f"Expected a {target.type} output socket")
        if source.id_data != target.id_data:
            raise ValueError("Both sockets must belong to this material")
        self._pending[target] = source

    @property
    def intensity(self) -> FloatSocket:
        """Scalar output of the channel’s attribute node, available as a nodebpy socket."""
        return FloatSocket(self._branch.attribute.outputs["Fac"])

    @property
    def _color_input(self):
        return self._branch.principled.inputs["Base Color"]

    @property
    def color(self) -> ColorSocket:
        """Socket feeding the branch color. Assign a color socket to reconnect it on successful exit."""
        return self._read(self._color_input, ColorSocket)

    @color.setter
    def color(self, value: ColorSocket):
        self._stage(self._color_input, value)

    @property
    def _output_input(self):
        return self._branch.filter.inputs["Shader"]

    @property
    def output(self) -> ShaderSocket:
        """Shader socket feeding the mesh filter or volume combiner. Assign a socket to replace this link."""
        return self._read(self._output_input, ShaderSocket)

    @output.setter
    def output(self, value: ShaderSocket):
        self._stage(self._output_input, value)


class VolumeShaderEdit(ShaderEdit):
    """Edit a volume branch, including its contrast input and alpha link."""

    @property
    def _color_input(self):
        return self._branch.microscopy_shading.inputs["Color"]

    @property
    def _output_input(self):
        return self._branch._connection[1].to_socket

    @property
    def contrast_input(self) -> FloatSocket:
        """Scalar socket feeding the contrast ramp. Assign a socket to process intensity before contrast."""
        return self._read(self._branch.contrast.inputs["Fac"], FloatSocket)

    @contrast_input.setter
    def contrast_input(self, value: FloatSocket):
        self._stage(self._branch.contrast.inputs["Fac"], value)

    @property
    def alpha(self) -> FloatSocket:
        """Scalar socket controlling the shading group’s alpha. Assign a socket to replace this link."""
        return self._read(self._branch.microscopy_shading.inputs["Alpha"], FloatSocket)

    @alpha.setter
    def alpha(self, value: FloatSocket):
        self._stage(self._branch.microscopy_shading.inputs["Alpha"], value)


@contextmanager
def edit_shader(editor):
    """Stage managed links until nodebpy finishes. Direct bpy edits remain live."""
    tree = editor._branch.node_tree
    frame = editor._branch.frame
    existing = set(tree.nodes)
    changed = []
    try:
        with TreeBuilder.shader(tree, arrange=None, split_inputs=False):
            yield editor
        if editor._branch.frame != frame:
            raise ReferenceError("The shader branch was replaced during editing")
        for node in set(tree.nodes) - existing:
            if node.parent is None:
                node.parent = frame
        for target, source in editor._pending.items():
            if isinstance(editor, VolumeShaderEdit) and target == editor._output_input and source.node.parent != frame:
                # A shared upstream shader must keep its own frame and identity.
                relay = tree.nodes.new("NodeReroute")
                relay.parent = frame
                tree.links.new(source, relay.inputs[0])
                source = relay.outputs[0]
            old = target.links[0] if target.is_linked else None
            muted = old.is_muted if old else False
            changed.append((target, old.from_socket if old else None, muted))
            tree.links.new(source, target).is_muted = muted
    except Exception:
        for target, original, muted in reversed(changed):
            if target.is_linked:
                tree.links.remove(target.links[0])
            if original is not None:
                tree.links.new(original, target).is_muted = muted
        for node in set(tree.nodes) - existing:
            tree.nodes.remove(node)
        raise
