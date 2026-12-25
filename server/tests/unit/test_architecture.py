"""Dependency direction is an executable architecture constraint."""

import ast
from pathlib import Path

import pytest

SERVER = Path(__file__).parents[2]
LIBRARY = SERVER / "packages" / "uyecat" / "src" / "uyecat"
MANAGER = SERVER / "src" / "uyemanager"
PACKAGES = {"uyecat": LIBRARY, "uyemanager": MANAGER}


@pytest.mark.parametrize("package", PACKAGES)
@pytest.mark.parametrize(
    ("layer", "forbidden"),
    [
        ("domain", ("app", "jobs", "infra", "worker", "cli", "core")),
        ("app", ("jobs", "infra", "worker", "cli", "core")),
        ("jobs", ("infra", "worker", "cli", "core")),
        ("worker", ("cli",)),
    ],
)
def test_inner_layers_do_not_import_outer_layers(
    package: str, layer: str, forbidden: tuple[str, ...]
) -> None:
    for path in (PACKAGES[package] / layer).rglob("*.py"):
        for name in _imports(path):
            assert not any(
                name == f"{owner}.{outer}" or name.startswith(f"{owner}.{outer}.")
                for owner in PACKAGES
                for outer in forbidden
            ), (path, name)


def test_the_library_does_not_import_the_manager() -> None:
    for path in LIBRARY.rglob("*.py"):
        assert not any(name.split(".")[0] == "uyemanager" for name in _imports(path)), path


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
    root = LIBRARY / "infra" / package
    others = [f"uyecat.infra.{other}" for other in SOURCE_PACKAGES if other != package]
    for path in root.rglob("*.py"):
        for name in _imports(path):
            assert not any(name == o or name.startswith(f"{o}.") for o in others), (path, name)


@pytest.mark.parametrize("source", ["discogs", "bandcamp"])
def test_source_storage_does_not_import_spotify_infrastructure(source: str) -> None:
    root = MANAGER / "infra" / "db" / source
    for path in root.rglob("*.py"):
        for name in _imports(path):
            assert name != "uyecat.infra.spotify", (path, name)
            assert not name.startswith("uyecat.infra.spotify."), (path, name)
