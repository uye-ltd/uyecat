# uyecat library

Reads and parses the Spotify, Discogs and Bandcamp music catalogs: typed entities, API clients and
the use cases that walk a source. It has no database and no CLI. Whoever uses it implements its
ports (repositories, unit of work, progress) and it asks them what is already stored; the
application in [server/](../../README.md) does that with PostgreSQL.

| Package | Contents |
| --- | --- |
| `uyecat.domain` | Entities, ports, errors and pure rules |
| `uyecat.app` | Scraping use cases, stopping and budgets, task lifecycle, quotas |
| `uyecat.infra` | HTTP pacing and retries; the Spotify, Discogs and Bandcamp clients |
| `uyecat.settings` | `UYECAT_*` settings of the sources |

Requires Python 3.14+. It is a member of the uv workspace in `server/`; its tests also run in an
environment of its own, which has no SQLAlchemy:

```bash
cd server
uv run poe test-lib
```

Conventions are in [AGENTS.md](AGENTS.md).
