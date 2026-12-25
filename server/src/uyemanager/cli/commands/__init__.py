from .auth import app as auth_app
from .backfill import app as backfill_app
from .bandcamp import app as bandcamp_app
from .catalog import app as catalog_app
from .completion import app as completion_app
from .db import app as db_app
from .discogs import app as discogs_app
from .library import app as library_app
from .scrape import app as scrape_app
from .search import app as search_app
from .serve import serve
from .show import app as show_app
from .task import app as task_app
from .worker import worker

__all__ = [
    "auth_app",
    "backfill_app",
    "bandcamp_app",
    "catalog_app",
    "completion_app",
    "db_app",
    "discogs_app",
    "library_app",
    "scrape_app",
    "search_app",
    "serve",
    "show_app",
    "task_app",
    "worker",
]
