"""Build only the generated API pages, without loading guide snippets or downloads."""
import sys

from mkdocs.commands.build import build
from mkdocs.config import load_config


if __name__ == "__main__":
    config = load_config(
        "mkdocs.yml",
        strict=True,
        site_dir=sys.argv[1],
        hooks=["docs_reference.py"],
        nav=[{"API reference": "python_reference.md"}],
        exclude_docs="/*\n!/api/\n!/python_reference.md\n!/node_reference.md",
    )
    build(config)
