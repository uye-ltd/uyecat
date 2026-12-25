"""Migrations run inside the CLI process (`db upgrade`, `db reset`) must leave its logging alone."""

import io
import logging

from alembic import command
from alembic.config import Config

from uyemanager.utils.misc import (
    find_project_root,
)


def test_a_migration_leaves_the_applications_logging_alone(
    clean_root_logger: logging.Logger,
) -> None:
    handler = logging.NullHandler()
    clean_root_logger.addHandler(handler)
    clean_root_logger.setLevel(logging.INFO)
    logger = logging.getLogger("uyecat.test_migration_logging")
    config = Config(str(find_project_root() / "alembic.ini"), output_buffer=io.StringIO())
    config.set_main_option("sqlalchemy.url", "postgresql+asyncpg://nobody@localhost/nothing")

    # Offline mode runs env.py and renders SQL without a database.
    command.upgrade(config, "e063d15435af", sql=True)

    assert handler in clean_root_logger.handlers
    assert logger.isEnabledFor(logging.INFO)
