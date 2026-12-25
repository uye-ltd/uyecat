"""The library stands alone: a consumer without a database must be able to import all of it."""

import subprocess
import sys

FORBIDDEN = ("uyemanager", "sqlalchemy", "asyncpg", "alembic", "typer")

IMPORT_EVERYTHING = """
import importlib, pkgutil, sys
import uyecat

for module in pkgutil.walk_packages(uyecat.__path__, "uyecat."):
    importlib.import_module(module.name)
print(*sys.modules)
"""


def test_no_module_of_the_library_loads_the_manager_or_a_database() -> None:
    command = [sys.executable, "-c", IMPORT_EVERYTHING]
    loaded = subprocess.run(command, check=True, capture_output=True, text=True).stdout.split()  # noqa: S603

    assert not {name.split(".")[0] for name in loaded} & set(FORBIDDEN)
