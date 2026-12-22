import ast
import copy
from pathlib import Path


def on_files(files, config):
    """Offer the same Python files as downloads and inline examples."""
    from mkdocs.structure.files import File

    examples = Path(config.docs_dir).parent / "design/python_api/examples"
    for script in sorted(examples.rglob("*.py")):
        files.append(File.generated(
            config, f"examples/{script.relative_to(examples).as_posix()}",
            abs_src_path=str(script),
        ))


def _node_reference(package, alias):
    """Render public groups, functions and result types without importing Blender during a docs build."""
    namespace = ast.parse((package / "__init__.py").read_text(encoding="utf-8"))
    modules = {
        item.name: statement.module
        for statement in namespace.body if isinstance(statement, ast.ImportFrom)
        for item in statement.names
    }
    exports = next(ast.literal_eval(stmt.value) for stmt in namespace.body
                   if isinstance(stmt, ast.Assign) and stmt.targets[0].id == "__all__")
    sections = []
    for name in exports:
        path = package.joinpath(*modules[name].split(".")).with_suffix(".py")
        module = ast.parse(path.read_text(encoding="utf-8"))
        group = next(stmt for stmt in module.body if getattr(stmt, "name", None) == name)
        if isinstance(group, ast.FunctionDef):
            sections.extend([
                f"### {name}", ast.get_docstring(group),
                f"```text\n{alias}.{name}({ast.unparse(group.args)}) -> {ast.unparse(group.returns)}\n```",
            ])
            continue
        members = {stmt.name: stmt for stmt in group.body if isinstance(stmt, (ast.ClassDef, ast.FunctionDef))}
        if "__init__" not in members:
            fields = [
                f"`.{ast.unparse(field.target)}` (`{ast.unparse(field.annotation)}`)"
                for field in group.body if isinstance(field, ast.AnnAssign)
            ]
            fields.extend(
                f"`.{method.name}` (`{ast.unparse(method.returns)}`)"
                for method in members.values() if isinstance(method, ast.FunctionDef)
                and any(ast.unparse(d) == "property" for d in method.decorator_list)
            )
            sections.extend([f"### {name}", ast.get_docstring(group), ", ".join(fields)])
            continue
        args = members["__init__"].args
        args.args.pop(0)  # self
        display_name = next(ast.literal_eval(stmt.value) for stmt in group.body
                            if isinstance(stmt, ast.Assign) and stmt.targets[0].id == "_name")
        constants = {stmt.targets[0].id: stmt.value for stmt in module.body
                     if isinstance(stmt, ast.Assign) and isinstance(stmt.targets[0], ast.Name)}
        args.defaults = [constants.get(arg.id, arg) if isinstance(arg, ast.Name) else arg
                         for arg in args.defaults]
        signature = ast.unparse(args)
        sections.extend([
            f"### {name}", f"**Blender group** `{display_name}`", ast.get_docstring(group),
            f"```text\n{alias}.{name}({signature})\n```",
        ])
        for label, accessor, prefix in (("Inputs", "_Inputs", "i"), ("Outputs", "_Outputs", "o")):
            sockets = [
                f"`.{prefix}.{ast.unparse(field.target)}` (`{ast.unparse(field.annotation)}`)"
                for field in members[accessor].body if isinstance(field, ast.AnnAssign)
            ]
            if name == "AddShaders" and prefix == "i":
                sockets = ["`.i[0]` through `.i[count - 1]` (`ShaderSocket`)"]
            if sockets:
                sections.append(f"**{label}** " + ", ".join(sockets))
    return "\n\n".join(sections)


def _python_reference(package):
    """Read the scripting API without requiring bpy or instantiating any models."""
    aliases = ("FilePath", "Image", "PixelSize", "Affine", "Palette", "Contrast",
               "CacheOption", "Resolution", "AlphaMode", "ImportScale", "Import", "ImportNode")
    definitions = {}
    modules = ("api/__init__", "api/api", "data_model", "blender_state/dataset",
               "blender_state/scene", "blender_state/node_updates", "blender_state/sources",
               "blender_objects/base", "blender_objects/multichannel", "blender_objects/channels",
               "blender_objects/channel_inputs", "blender_objects/styles", "blender_objects/shader_edit")
    for module in modules:
        for item in ast.parse((package / f"{module}.py").read_text(encoding="utf-8")).body:
            if isinstance(item, (ast.ClassDef, ast.FunctionDef)):
                definitions.setdefault(item.name, []).append(item)
            elif isinstance(item, (ast.Assign, ast.AnnAssign)):
                target = item.targets[0] if isinstance(item, ast.Assign) else item.target
                if isinstance(target, ast.Name) and target.id in (*aliases, "__all__"):
                    definitions[target.id] = [item]

    def members(cls):
        for base in cls.bases:
            name = ast.unparse(base).split("[")[0]
            if name in definitions:
                yield from members(definitions[name][0])
        yield from cls.body

    def functions(name, variants):
        # Show both overloads in place of their wider dispatch signature.
        lines = []
        for method in variants[:-1] or variants:
            decorators = {ast.unparse(d) for d in method.decorator_list}
            result = ast.unparse(method.returns).strip("'") if method.returns else ""
            if decorators & {"property", "cached_property", "MiNObject.object.getter"}:
                lines.append(f"{name}: {result}")
            else:
                args = copy.copy(method.args)
                if args.args and args.args[0].arg in ("self", "cls"):
                    args.args = args.args[1:]
                lines.append(f"{name}({ast.unparse(args)})" + (f" -> {result}" if result else ""))
        doc = ast.get_docstring(variants[-1])
        return "\n".join(lines + ([f"# {doc.splitlines()[0]}"] if doc else []))

    sections = ["## Loading and updates"]
    # Context handles are returned by branch.edit(), without a top-level constructor.
    exports = ast.literal_eval(definitions["__all__"][0].value)
    for name in [*exports, "ShaderEdit", "VolumeShaderEdit"]:
        variants = definitions[name]
        obj = variants[-1]
        if isinstance(obj, ast.FunctionDef):
            sections.append(f"```python\n{functions('micn.' + name, variants)}\n```")
        elif isinstance(obj, ast.ClassDef):
            sections.extend([f"## {name}", ast.get_docstring(obj) or ""])
            fields, methods = {}, {}
            for item in members(obj):
                if isinstance(item, ast.AnnAssign):
                    field = ast.unparse(item.target)
                    if field.startswith("_") or field == "min_type":
                        continue
                    annotation = ast.unparse(item.annotation).replace("_dataset.", "")
                    if annotation.startswith("Annotated["):
                        annotation = ast.unparse(item.annotation.slice.elts[0]).replace("_Channel", "ChannelModel")
                    desc = next((kw.value.value for kw in ast.walk(item)
                                 if isinstance(kw, ast.keyword) and kw.arg == "description"), "")
                    annotation = annotation.strip("'")
                    fields[field] = f"- `{field}: {annotation}` {desc}".rstrip()
                elif isinstance(item, ast.FunctionDef):
                    if item.name == "__init__" and name in ("Dataset", "Scene", "MultiChannelObject"):
                        methods[name] = [item]
                    elif item.name == "__call__" or not item.name.startswith("_"):
                        if item.name == "model_post_init" or any(ast.unparse(d).endswith(".setter")
                                                               for d in item.decorator_list):
                            continue
                        if item.name in methods and "overload" not in {
                            ast.unparse(d) for d in methods[item.name][-1].decorator_list
                        }:
                            methods[item.name] = []
                        methods.setdefault(item.name, []).append(item)
            if fields:
                sections.append("\n".join(fields.values()))
            if methods:
                signatures = "\n".join(functions(key, variants) for key, variants in methods.items())
                sections.append(f"```python\n{signatures}\n```")

    sections.append("## Type aliases")
    sections.append("```python\n" + "\n".join(ast.unparse(definitions[k][0]) for k in aliases) + "\n```")
    return "\n\n".join(sections)


def define_env(env):
    @env.macro
    def python_reference():
        return _python_reference(Path(env.project_dir) / "microscopynodes")

    @env.macro
    def node_reference(kind):
        package = Path(env.project_dir) / "microscopynodes" / "nodes" / kind
        return _node_reference(package, {"geometry": "mg", "shader": "ms"}[kind])
    
    @env.macro
    def youtube(video_id, width=360, height=200):
        return f'''
<div class="yt-lazy" data-id="{video_id}" style="width:{width}px; height:{height}px;">
  <div class="yt-thumbnail" style="background-image: url('https://img.youtube.com/vi/{video_id}/hqdefault.jpg');">
    <div class="yt-play-button"></div>
    <div class="yt-overlay-text">
      Click to load video from YouTube.<br />
      By clicking, you agree to YouTube’s privacy policy.
    </div>
  </div>
</div>
'''

    @env.macro
    def svg(name, css_style='icon'):
        # Adjust path relative to your mkdocs root directory
        full_path = Path(env.project_dir) / "docs" / "html_blender_icons" / f"{name}.svg"
        try:
            with open(full_path, "r", encoding="utf-8") as f:
                return f'<span class="{css_style}">{f.read()}</span>'
        except Exception as e:
            return f"<!-- ERROR loading SVG: {e} -->"

