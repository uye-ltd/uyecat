# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

A Typer CLI that scrapes the Spotify Web API catalog for a single artist — artist, releases, tracks
and credited collaborators — into a local PostgreSQL database.

Distribution name: `spotify-scraper` | Python package: `spotify_scraper` | Entry point: `spotify-scraper`

## Commands

This project uses [uv](https://docs.astral.sh/uv/) for package management.

```bash
# Install dependencies
uv sync --all-extras

# Run the CLI
uv run spotify-scraper --help

# Tasks via taskipy (uv run task <name>)
uv run task lint           # ruff check .
uv run task fmt            # ruff format .
uv run task typecheck      # mypy src/ tests/
uv run task test           # pytest (parallel, 80% coverage enforced)
uv run task test-fast      # pytest --no-cov -n auto
uv run task audit          # pip-audit
uv run task up             # docker compose up -d postgres
uv run task down           # docker compose down
uv run task migrate        # alembic upgrade head
uv run task makemigration  # alembic revision --autogenerate -m

# Containers
docker compose run --rm app scrape artist <id>   # starts postgres + migrate first
docker compose run --rm migrate                  # alembic upgrade head only

# Install pre-commit hooks
uv run pre-commit install

# Versioning
uv run cz bump

# Docs
uv run --group docs mkdocs serve
```

## CI/CD

`.github/workflows/ci.yml` triggers on push/PR to `main` and `dev`. One job:

- **`ci`** — ruff format check → ruff lint → mypy (`src/` and `tests/`) → `docker compose config`
  → pytest → pip-audit → trivy (CRITICAL/HIGH CVE scan).

Database tests start a throwaway Postgres container via testcontainers, so the job needs Docker
(present on `ubuntu-latest`). `SPOTIFY_SCRAPER_TEST_DB_URL` reuses an existing database instead.

`.github/workflows/release.yml` triggers on version tags (`v*`) and manual `workflow_dispatch`:
builds the site with `mkdocs build` and deploys to GitHub Pages. There is **no PyPI publish**.

Dependabot opens weekly PRs for pip packages and GitHub Actions (`.github/dependabot.yml`).

## Architecture

Clean architecture. Dependencies point inwards: `domain` ← `application` ← `infrastructure` / `cli`.
`domain` imports nothing from the rest of the project.

```
src/spotify_scraper/
  main.py                        Entry point: setup_logging(), get_console(), app()
  cli/
    app.py                       Root Typer app; global options; registers command groups
    runner.py                    run_with_context(): asyncio bridge + ScraperError -> exit 1
    progress.py                  Rich adapter for the ProgressReporter port
    callbacks/, commands/        Eager option callbacks; scrape, search, show, db, completion
  application/
    scrape_artist.py             ScrapeArtistUseCase — orchestration only
    scan_library.py              ScanLibraryUseCase — one source per task, snapshot-gated
    deepen.py                    DeepenUseCase — full catalogue per owed artist, in slices
    backfill.py                  BackfillUseCase — replays raw_payloads through the mappers
    stop.py                      StopController/RunLimits — cooperative stopping and budgets
    queries.py                   SearchArtists / ShowArtist / ShowTask / Stats use cases
    task_scope.py                TaskScopedCatalogRepository — provenance decorator
    dto.py, progress.py          ScrapeRequest/ScrapeReport; NullProgressReporter
  domain/
    models.py                    Frozen slotted dataclasses and StrEnums
    ports.py                     Protocols: CatalogGateway, CatalogRepository, UnitOfWork,
                                 UnitOfWorkFactory, ProgressReporter
    errors.py                    ScraperError hierarchy
  infrastructure/
    spotify/                     auth (app-only), user_auth + pkce + callback (PKCE),
                                 ratelimit, client, pagination, schemas, mappers,
                                 gateway (catalog), library_gateway (/me/*), refs
    db/                          engine, models, identity, mappers, repositories, uow,
                                 token_store
  core/
    settings.py                  ApiSettings | DbSettings | ScrapeSettings composed into Settings
    container.py                 Composition root: app_context()
  utils/                         console, log, output, stdin, meta, format, emoji, progress, misc
migrations/                      Alembic (async env.py)
docker/Dockerfile, compose.yaml
```

All internal imports are **absolute**, using the `spotify_scraper.` prefix.

### Adding a command group

Create a file in `src/spotify_scraper/cli/commands/`, define a `Typer` app, export it from
`__init__.py`, then `app.add_typer(...)` in `src/spotify_scraper/cli/app.py`. Commands stay
synchronous and call `run_with_context(handler)` from `cli/runner.py`, which builds the
`AppContext` and maps `ScraperError` to exit code 1.

### Configuration via environment variables

All Pydantic `BaseSettings`, read from env vars and `.env`:

- Spotify API and scrape behaviour: `SPOTIFY_SCRAPER_*` (`ApiSettings`, `ScrapeSettings`)
- Database: `SPOTIFY_SCRAPER_DB_*` (`DbSettings`)
- Console: `SPOTIFY_SCRAPER_CONSOLE_*`
- Logging: `SPOTIFY_SCRAPER_LOG_*`

`.env.example` documents every variable; `docs/gen_config_page.py` turns it into the docs
Configuration page, so keep the `NAME=value  # description` format.

`get_settings()` and `get_console()` are `@cache`-decorated.

### Authorization

Two modes, chosen per command by `app_context(settings, auth=..., scopes=...)`:
`scrape`/`search`/`show`/`db` run app-only (Client Credentials); `library`/`auth` run as the user
(Authorization Code with PKCE, no client secret). A user token also works for catalog endpoints,
so a deep library sweep needs one client, not two.

Scopes are declared per command and checked **eagerly in `app_context`**, before a task row
exists — a missing consent is not a failed scrape. The token lives in `oauth_tokens` in the same
database, which is why containers need no extra plumbing, and `db reset` carries it across.
See `docs/auth.md` before touching `user_auth.py`, `pkce.py` or `callback.py`.

### Spotify API constraints

The live OpenAPI schema marks the batch endpoints (`GET /artists`, `/albums`, `/tracks`),
`/artists/{id}/top-tracks`, `/related-artists`, `/audio-features`, `/audio-analysis`,
`/recommendations`, `/markets` and `/browse/*` as deprecated, plus many individual fields
(`artist.genres`, `artist.popularity`, `artist.followers`, `album.label`, `track.popularity`,
`track.preview_url`, `*.available_markets`). They still answer for this app, so
`SPOTIFY_SCRAPER_ALLOW_DEPRECATED` defaults to `true` (batch forms, ~4x faster end to end) with
automatic fallback to the singular endpoints on the first 403/410. Set it to `false` for strict
mode; the stored result is identical. Deprecated *fields* are always stored when present. See
`docs/spotify_api.md` before touching `infrastructure/spotify/`.

All HTTP goes through `SpotifyHttpClient`, which owns auth, the token bucket, the concurrency
semaphore, retries (429 `Retry-After`, 5xx backoff, one 401 refresh) and error mapping.

### Incremental sweeps and stopping

A sweep must survive a rate limit measured in a rolling 30-second window, so nothing assumes one
run finishes. **Resuming is re-running the same command**; there is no cursor.

`playlists.items_snapshot_id` records the snapshot whose items are actually stored, written only
by `mark_playlist_items_fetched` in the same transaction as `replace_playlist_tracks`. Comparing
against `playlists.snapshot_id` instead would be wrong: that is written when the playlist is
merely *seen*, so a run that died straight after would mark it done forever. `--force` bypasses
the gate.

`StopController` (`application/stop.py`) carries a stop request — SIGINT/SIGTERM from
`cli/runner.py`, an exhausted quota, or a spent `RunLimits` budget — and use cases consult it
**between** units of work, never inside one. A stopped run closes its task as `partial` with its
counters; `failed` exits 1, `partial` exits 0, because committed work plus a repeatable command
is not an error. `QuotaExhaustedError` (domain) is what lets the application layer tell "the
allowance is spent" from "the request was wrong" without importing infrastructure.

Budgets are checked here rather than raised from the client so they can never truncate an item;
the request count comes through the narrow `RequestMeter` port, which `SpotifyHttpClient`
satisfies structurally.

`DeepenUseCase` picks its artists with `artists_to_deepen`, a query over `task_entities` joined to
credit position — not a list carried out of the sweep. That is what lets deepening run days later,
from any source, in slices, and it is the main payoff of storing provenance.

### Identity and multi-source

Primary keys are surrogate `bigserial`; provider ids live in `*_external_ids` with
`UNIQUE(source, external_id)` and `UNIQUE(entity_id, source)`. That is what lets a second source
(MusicBrainz, Discogs — already in the `data_source` enum) describe the same entity later. Only
Spotify is scraped today and no cross-source matching exists yet.

The internal id is **through-going**: domain entities carry `id: int | None`, `None` until stored
and always set on reads. Writes key off `SourceId`, never `id` — it is all the API gives us.
`infrastructure/db/identity.py` resolves provider ids to internal ones, batched and cached per
unit of work; it mints a stub row (`is_stub = true`, empty name) for ids it has not seen. Adding an
entity type means one line in its `REGISTRY`.

`isrc`/`upc`/`ean` stay ordinary columns: an ISRC identifies a recording, so two tracks can share
one and it cannot serve as an identity.

### Persistence

Native PG enums. Parents are upserted with
`ON CONFLICT DO UPDATE`; child collections (images, copyrights, credits, markets, genres) are
deleted and re-inserted for the parents being written. Collaborator placeholders use
`ON CONFLICT DO NOTHING` so they never overwrite a fully scraped artist. `raw_payloads` keeps the
verbatim JSON, and `spotify-scraper backfill` replays it through the current mappers with no API
calls — that is what the table is for, so prefer improving a mapper plus a backfill over re-scraping.

A track embeds a *simplified* album (no `label`, `popularity`, `copyrights`, `external_ids`).
Those go through `upsert_album_stubs`, whose row dict omits the unknown columns so `_upsert` leaves
them alone; writing one through `upsert_albums` would null them out on a fully fetched album.
See `docs/data_model.md`.

### Tasks and provenance

`tasks` is the generic job record: `kind` (enum, currently only `artist_catalog`), `target`, and a
`params` JSONB holding everything kind-specific, so a new task kind needs an enum value and no
schema change. `parent_id` is reserved for composite jobs and is always `NULL` today.

`task_entities` records which task saw which entity, with a `role` (`target` / `member` /
`discovered`) and `added_at` where the provider supplies it. `member` is what replaces a
`saved_tracks` table. Roles only ever get more specific, so link ordering cannot demote one.

**It accumulates and is never rewritten**:
writes are `ON CONFLICT … DO UPDATE SET last_seen_at` only, it takes no part in the
delete-then-insert used for child collections, and the only removal is the cascade from deleting
the task. This rule is the point of the feature — see the docstring on `TaskEntityRow`.

Provenance is applied by `TaskScopedCatalogRepository` (`application/task_scope.py`), a decorator
over the `CatalogRepository` port. `SqlAlchemyUnitOfWork` wraps the repository in it whenever the
factory is given a `task_id`, so any use case that calls `upsert_*` gets provenance without knowing
the decorator exists — that is how future task kinds inherit it for free. Delegation is spelled
out method by method rather than proxied, so mypy catches a port method the decorator forgot.

Migrations are hand-checked after autogeneration: Alembic does not emit `DROP TYPE` for enums, so
the initial migration drops them explicitly in `downgrade()` via its `ENUM_TYPES` tuple. `tests/db/test_migrations.py` runs
`alembic check` to catch model/migration drift.

### Logging

`setup_logging()` bridges structlog through stdlib via `ProcessorFormatter`. Console output uses
`ConsoleRenderer` by default; `SPOTIFY_SCRAPER_LOG_USE_JSON_FORMATTER=true` switches it to JSON.
File output is always JSON. Use `structlog.contextvars.bind_contextvars(...)` for request context.

## Tests

```
tests/unit/         Pure logic: refs, rate limiting, schema -> domain mappers
tests/spotify/      respx-mocked HTTP: auth, client, pagination, gateway
tests/application/  Use cases and the provenance decorator against in-memory fakes (fakes.py)
tests/db/           Real Postgres via testcontainers: repositories, identity, multisource,
                    task links, token store, migrations, end-to-end scrape
tests/cli/          CliRunner with the composition root patched to the fakes
tests/core/         Settings and container wiring
tests/fixtures/spotify/  Recorded API payloads, shaped from the OpenAPI schema
```

Database tests carry `pytest.mark.xdist_group("db")` and `addopts` sets `--dist loadgroup`, so they
all land on one xdist worker and share a single container.

## Type Checking

MyPy runs in strict mode over `src/` and `tests/`. All new code must have complete type
annotations. Python 3.13+ union syntax (`X | Y`) is preferred over `Optional[X]`.
