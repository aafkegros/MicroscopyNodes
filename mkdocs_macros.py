import ast
from pathlib import Path


def _node_reference(package, alias):
    """Render the public node classes without importing Blender during a docs build."""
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
        group = next(cls for cls in module.body if isinstance(cls, ast.ClassDef) and cls.name == name)
        members = {stmt.name: stmt for stmt in group.body if isinstance(stmt, (ast.ClassDef, ast.FunctionDef))}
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


def define_env(env):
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

