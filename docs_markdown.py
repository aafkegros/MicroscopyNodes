"""Standalone Markdown for the public objects and node pages collected by docs_reference."""
import re

import black


def _link(title):
    slug = title.lower().replace(" ", "-").replace(".", "")
    return f"[{title}](#{slug})"


def _signature(function, name, *, constructor=False):
    """Use each declared overload, excluding the more permissive implementation."""
    for variant in function.overloads or [function]:
        signature = variant.signature(name=name, return_type=not constructor)
        formatted = black.format_str(f"def {signature}: pass", mode=black.Mode(line_length=88))
        yield formatted.removeprefix("def ").rsplit(":", 1)[0]


def _declaration(obj, constructor):
    if obj.is_class:
        init = obj.all_members.get("__init__")
        if constructor and init:
            yield from _signature(init, obj.name, constructor=True)
    elif obj.is_function:
        yield from _signature(obj, obj.name)
    else:
        text = obj.name
        if obj.is_attribute and obj.annotation is not None:
            text += f": {obj.annotation}"
        # Instance assignments describe runtime state, not field defaults.
        if obj.value is not None and (
            "instance-attribute" not in obj.labels or "class-attribute" in obj.labels
            or "dataclass" in obj.parent.labels
        ):
            text += f" = {obj.value}"
        yield text


def _object(obj, owner=None, *, constructor=False):
    yield f"#### `{owner}.{obj.name}`" if owner else f"### {obj.name}"
    declarations = list(_declaration(obj, constructor))
    if declarations:
        yield "```python\n" + "\n\n".join(declarations) + "\n```"
    if obj.docstring:
        yield obj.docstring.value
    if obj.is_class:
        init = obj.all_members.get("__init__")
        if constructor and init and init.docstring:
            yield init.docstring.value
        members = sorted(obj.all_members.values(), key=lambda m: (m.is_function, m.name))
        for member in members:
            if member.name.startswith("_") and member.name != "__call__":
                continue
            if member.name in {"min_type", "model_post_init"}:
                continue
            yield from _object(member, obj.name)


def _node_section(markdown):
    """Nest a node page and escape union types for GitHub-style Markdown tables."""
    heading, details = markdown.split("\n\n", 1)
    yield "#" + heading
    names = re.findall(r"^## (.+)$", details, re.MULTILINE)
    yield " · ".join(map(_link, names))

    def escape_type(match):
        return match["prefix"] + match["type"].replace("|", r"\|")

    details = re.sub(r"^(?P<prefix>\| .+? \| `)(?P<type>[^`]+)", escape_type, details, flags=re.MULTILINE)
    yield re.sub(r"^## ", "### ", details, flags=re.MULTILINE)


def render_reference(package, sections, node_pages):
    """Link the exported objects within one file, independent of the site's URL."""
    contents = []
    body = []
    for title, items in sections.items():
        contents.append(f"- {_link(title)}")
        body.append(f"## {title}")
        if title == package["recipes"].path:
            body.append(package["recipes"].docstring.value)
        body.append(" · ".join(_link(item.name) for item in items))
        for item in items:
            body.extend(_object(item, constructor=title == "Classes"))

    nodes = package["nodes"]
    contents.append(f"- {_link(nodes.path)}")
    body.extend([f"## {nodes.path}", nodes.docstring.value])
    for title, markdown in node_pages.items():
        contents.append(f"  - {_link(title)}")
        body.extend(_node_section(markdown))

    return "\n\n".join(["# Microscopy Nodes Python API", package.docstring.value,
                         "\n".join(contents), *body]) + "\n"
