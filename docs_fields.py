"""Adapt Pydantic fields and databpy properties for static API documentation."""
import ast

from griffe import Docstring, Extension


class ModelFields(Extension):
    def on_function_node(self, *, node, **kwargs):
        # Griffe otherwise renders the inherited databpy getter as object().
        for index, decorator in enumerate(node.decorator_list):
            if ast.unparse(decorator) == "MiNObject.object.getter":
                node.decorator_list[index] = ast.copy_location(ast.Name(id="property"), decorator)

    def on_attribute_instance(self, *, node, attr, **kwargs):
        if not isinstance(node, ast.AnnAssign):
            return
        for call in ast.walk(node):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.func.id != "Field":
                continue
            args = {kw.arg: kw.value for kw in call.keywords}
            if "description" in args:
                attr.docstring = Docstring(ast.literal_eval(args["description"]), parent=attr)
            if call is node.value:
                attr.value = ast.unparse(args["default"]) if "default" in args else None
            elif attr.path == "microscopynodes.models.dataset._Dataset.channels":
                # The public DatasetModel specializes _Dataset[ChannelModel].
                attr.annotation = "list[ChannelModel]"
            break
