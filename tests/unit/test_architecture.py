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


def _imports(path: Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


SOURCE_PACKAGES = ("spotify", "discogs", "bandcamp")


@pytest.mark.parametrize("package", SOURCE_PACKAGES)
def test_source_packages_do_not_import_each_other(package: str) -> None:
    """A package that does not exist yet passes vacuously."""
    root = Path(__file__).parents[2] / "src" / "spotify_scraper" / "infra" / package
    others = [f"spotify_scraper.infra.{other}" for other in SOURCE_PACKAGES if other != package]
    for path in root.rglob("*.py"):
        for name in _imports(path):
            assert not any(name == o or name.startswith(f"{o}.") for o in others), (path, name)


@pytest.mark.parametrize("source", ["discogs", "bandcamp"])
def test_source_storage_does_not_import_spotify_infrastructure(source: str) -> None:
    root = Path(__file__).parents[2] / "src" / "spotify_scraper" / "infra" / "db" / source
    for path in root.rglob("*.py"):
        for name in _imports(path):
            assert name != "spotify_scraper.infra.spotify", (path, name)
            assert not name.startswith("spotify_scraper.infra.spotify."), (path, name)
