"""Dependency direction is an executable architecture constraint."""

import ast
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("layer", "forbidden"),
    [
        ("domain", ("app", "infra", "cli", "core")),
        ("app", ("infra", "cli", "core")),
    ],
)
def test_inner_layers_do_not_import_outer_layers(layer: str, forbidden: tuple[str, ...]) -> None:
    root = Path(__file__).parents[2] / "src" / "spotify_scraper" / layer
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = (
                [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else ([alias.name for alias in node.names] if isinstance(node, ast.Import) else [])
            )
            for name in names:
                assert not any(
                    name == f"spotify_scraper.{outer}"
                    or name.startswith(f"spotify_scraper.{outer}.")
                    for outer in forbidden
                ), (path, name)
