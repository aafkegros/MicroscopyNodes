"""Generate the reference from public exports, without importing Blender."""
import ast
from pathlib import Path

from griffe import load, load_extensions
from mkdocs.structure.files import File

from docs_markdown import render_reference


class _MarkdownDownload(File):
    """Copy the generated Markdown verbatim instead of rendering it as a page."""

    def is_documentation_page(self):
        return False


def _signature_types(package, exports):
    """Include local aliases and edit handles used in public annotations."""
    references = {}
    public = {item.canonical_path for item in exports}
    for obj in exports:
        for member in obj.all_members.values() if obj.is_class else [obj]:
            if member.name.startswith("_") and member.name not in ("__init__", "__call__"):
                continue
            if member.is_function:
                annotations = [member.returns, *(p.annotation for p in member.parameters)]
            elif member.is_attribute:
                annotations = [member.annotation]
            else:
                continue
            for annotation in annotations:
                if not hasattr(annotation, "iterate"):
                    continue
                for token in annotation.iterate():
                    path = getattr(token, "canonical_path", "")
                    if not path.startswith(package.path + ".") or path in public:
                        continue
                    target = package[path.removeprefix(package.path + ".")]
                    if target.is_private or target.canonical_path in public:
                        continue
                    if target.is_attribute or target.is_type_alias or (
                        target.is_class and str(annotation).startswith("AbstractContextManager[")
                    ):
                        references[path] = target
    return references.values()


def on_files(files, config):
    package = load("microscopynodes", search_paths=[Path(config.docs_dir).parent],
                   allow_inspection=False, extensions=load_extensions("docs_fields"))
    exports = [package[name] for name in package.exports]
    functions = [item for item in exports if item.is_function]
    classes = [item for item in exports if item.is_class]
    types = [item for item in exports if item.is_attribute or item.is_type_alias]
    types.extend(_signature_types(package, exports))

    def page(path, text):
        files.append(File.generated(config, path, content=text + "\n"))
        return path

    nav = [{"Overview": "python_reference.md"}]
    download = "api/microscopynodes-api.md"
    index = ["# microscopynodes", f"[Download the Markdown API reference]({download}){{download}}",
             package.docstring.value]
    sections = {"Functions": functions, "Classes": classes, "Types": types}
    for title, items in sections.items():
        items.sort(key=lambda item: item.name.casefold())
        index.append(f"## {title}")
        links, directives, class_pages = [], [], []
        for obj in items:
            directive = f"::: {obj.path}"
            if title == "Classes":
                path = f"api/{obj.name}.md"
                directive += "\n    options:\n      heading_level: 1\n      merge_init_into_class: true"
                class_pages.append({obj.name: page(path, directive)})
                links.append(f"[`{obj.name}`]({path})")
            else:
                directives.append(directive)
                links.append(f"[`{obj.name}`](api/{title.lower()}.md#{obj.path})")
        index.append(" · ".join(links))
        nav.append({title: class_pages or page(f"api/{title.lower()}.md", "\n\n".join([f"# {title}", *directives]))})

    recipes = package["recipes"]
    sections[recipes.path] = [recipes[name] for name in sorted(recipes.exports)]
    directives = [f"::: {item.path}" for item in sections[recipes.path]]
    path = page("api/recipes.md", "\n\n".join([f"# {recipes.path}", recipes.docstring.value, *directives]))
    nav.append({recipes.path: path})
    index.append(f"## [{recipes.path}]({path})")

    nodes = package["nodes"]
    nav.append({nodes.path: "node_reference.md"})
    node_index = [f"# {nodes.path}", nodes.docstring.value]
    node_pages = {}
    for kind in sorted(nodes.exports):
        module = nodes[kind]
        groups = [module[name] for name in sorted(module.exports, key=str.casefold)]
        node_pages[module.path] = _node_reference(module, groups)
        path = page(f"api/{kind}.md", node_pages[module.path])
        nav.append({module.path: path})
        node_index.append(f"## [{module.path}]({path})")
        node_index.append(" · ".join(f"[`{g.name}`]({path}#{g.name.lower()})" for g in groups))
    page("node_reference.md", "\n\n".join(node_index))
    index.append("## [microscopynodes.nodes](node_reference.md)")
    page("python_reference.md", "\n\n".join(index))
    markdown = render_reference(package, sections, node_pages)
    files.append(_MarkdownDownload.generated(config, download, content=markdown))
    for section in config.nav:
        if isinstance(section, dict) and "API reference" in section:
            section["API reference"] = nav


def _node_signature(alias, name, args, returns=None):
    """Wrap long annotated constructors like the Python reference."""
    import black

    result = f" -> {ast.unparse(returns)}" if returns else ""
    declaration = f"def {name}({ast.unparse(args)}){result}: pass"
    formatted = black.format_str(declaration, mode=black.Mode(line_length=80))
    signature = formatted.removeprefix("def ").rsplit(":", 1)[0]
    return f"```text\n{alias}.{signature}\n```"


def _node_reference(namespace, groups):
    """Render Blender names and typed sockets from the exported groups."""
    sections = [
        f"# {namespace.path}", namespace.docstring.value,
        "Menu inputs accept a listed string or a `MenuLink` such as a nodebpy menu socket. "
        "Pass `None` to use the group default.",
    ]
    alias = namespace.path
    for item in groups:
        name = item.name
        path = item.filepath
        module = ast.parse(path.read_text(encoding="utf-8"))
        original = item.canonical_path.rsplit(".", 1)[-1]
        group = next(stmt for stmt in module.body if getattr(stmt, "name", None) == original)
        if isinstance(group, ast.FunctionDef):
            sections.extend([
                f"## {name}", ast.get_docstring(group) or "",
                _node_signature(alias, name, group.args, group.returns),
            ])
            continue
        members = {stmt.name: stmt for stmt in group.body if isinstance(stmt, (ast.ClassDef, ast.FunctionDef))}
        if "__init__" not in members:
            fields = [
                f"`.{ast.unparse(field.target)}` (`{ast.unparse(field.annotation)}`)"
                for field in group.body if isinstance(field, ast.AnnAssign)
            ]
            fields.extend(
                f"`.{method.name}` (`{ast.unparse(method.returns)}`) — {ast.get_docstring(method)}"
                for method in members.values() if isinstance(method, ast.FunctionDef)
                and any(ast.unparse(d) == "property" for d in method.decorator_list)
            )
            sections.extend([f"## {name}", ast.get_docstring(group) or "", ", ".join(fields)])
            continue
        args = members["__init__"].args
        args.args.pop(0)  # self
        display_name = next(ast.literal_eval(stmt.value) for stmt in group.body
                            if isinstance(stmt, ast.Assign) and stmt.targets[0].id == "_name")
        constants = {stmt.targets[0].id: stmt.value for stmt in module.body
                     if isinstance(stmt, ast.Assign) and isinstance(stmt.targets[0], ast.Name)}
        constants.update({stmt.target.id: stmt.value for stmt in module.body
                          if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value})
        args.defaults = [constants.get(arg.id, arg) if isinstance(arg, ast.Name) else arg
                         for arg in args.defaults]
        sections.extend([
            f"## {name}", f"**Blender group** `{display_name}`", ast.get_docstring(group) or "",
            _node_signature(alias, name, args),
        ])
        # Named Literal aliases may live outside the public group namespace.
        owner = item.final_target.parent
        for key in sorted({node.id for node in ast.walk(args) if isinstance(node, ast.Name)}):
            symbol = owner.members.get(key)
            if symbol is None or not getattr(symbol, "target_path", owner.path).startswith("microscopynodes."):
                continue
            choices = str(getattr(symbol, "value", ""))
            if choices.startswith("Literal["):
                sections.append(f"`{key} = {choices}`")
        if any(ast.unparse(base) == "_ImportAccess" for base in group.bases):
            sections.append("**Managed import** available through `obj.sources[label]` or `channel.import_node`")
            access = ast.parse(path.with_name("_import_access.py").read_text(encoding="utf-8"))
            base = next(cls for cls in access.body if isinstance(cls, ast.ClassDef) and cls.name == "_ImportAccess")
            properties = ["| Property | Type | Description |", "| --- | --- | --- |"]
            methods = []
            overloaded = set()
            for method in [*base.body, *group.body]:
                if not isinstance(method, ast.FunctionDef) or method.name.startswith("_"):
                    continue
                decorators = {ast.unparse(d) for d in method.decorator_list}
                if "property" in decorators:
                    description = " ".join((ast.get_docstring(method) or "").split())
                    properties.append(f"| `.{method.name}` | `{ast.unparse(method.returns)}` | {description} |")
                    continue
                if "overload" in decorators or method.name not in overloaded:
                    method.args.args.pop(0)
                    methods.append(_node_signature("import_node", method.name, method.args, method.returns))
                if "overload" in decorators:
                    overloaded.add(method.name)
                elif description := ast.get_docstring(method):
                    methods.append(description)
            sections.append("\n".join(properties))
            if name == "ImportMicroscopyVolume":
                fields = next(cls for cls in access.body if isinstance(cls, ast.ClassDef) and cls.name == "ImportSettings")
                settings = [f"`.{ast.unparse(f.target)}` (`{ast.unparse(f.annotation)}`)"
                            for f in fields.body if isinstance(f, ast.AnnAssign)]
                sections.extend(["**ImportSettings**", ", ".join(settings)])
            sections.extend([*methods, "**Geometry Nodes sockets**"])
        rows = ["| Socket | Type |", "| --- | --- |"]
        for accessor, prefix in (("_Inputs", "i"), ("_Outputs", "o")):
            sockets = [
                f"| `.{prefix}.{ast.unparse(field.target)}` | `{ast.unparse(field.annotation)}` |"
                for field in members[accessor].body if isinstance(field, ast.AnnAssign)
            ]
            if name == "AddShaders" and prefix == "i":
                sockets = ["| `.i[0]` through `.i[count - 1]` | `ShaderSocket` |"]
            rows.extend(sockets)
        sections.append("\n".join(rows))
    return "\n\n".join(sections)
