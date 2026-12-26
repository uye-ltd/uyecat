# AGENTS.md

`uyemanager`: the database, the migrations, the catalog build and the `uyecat` command. The sources
are read by the [library](packages/uyecat/AGENTS.md).

Distribution name: `uyemanager` | Python package: `uyemanager` | Entry point: `uyecat`

## Load instructions by path

| Task | Read |
| --- | --- |
| Anything in `packages/uyecat/`, a source client, a scrape, stopping and quotas | [library guide](packages/uyecat/AGENTS.md) |
| `infra/db/`, `migrations/`, identity, persistence, tasks and provenance, the catalog build | [storage guide](docs/agents/storage.md) |
| `deepen`, `library status`, their cost estimate | [sweeps guide](docs/agents/sweeps.md) |
| `jobs/`, `worker/`, `infra/db/jobs/`, the queue, scan settings | [Jobs](docs/jobs.md) and [the rules below](#jobs) |
| `api/`, `infra/keycloak.py`, routes, wire models, `uyecat serve` | [API](docs/api.md) and [the rules below](#api) |
| Compose, env files, hooks, CI | [local development](../docs/agents/local-dev.md) |

## Commands

This project uses [uv](https://docs.astral.sh/uv/) for package management; run everything here, in
`server/`.

```bash
uv sync --all-groups
uv run uyecat --help

# Tasks via poethepoet (uv run poe <name>)
uv run poe check               # fmt-check, lint, lint-imports, typecheck, test, test-lib
uv run poe quick               # lint, lint-imports, typecheck
uv run poe fmt                 # ruff format . (rewrites files)
uv run poe fmt-check           # ruff format --check .
uv run poe lint                # ruff check .
uv run poe lint-imports        # import-linter contracts
uv run poe typecheck           # mypy
uv run poe test                # pytest (parallel, 80% coverage enforced)
uv run poe test-fast           # pytest --no-cov
uv run poe test-lib            # the library's tests without SQLAlchemy
uv run poe test-migrations-17  # migrations on Postgres 17, as the local database
uv run poe openapi             # export the schema to ../client/openapi/openapi.json
uv run poe audit               # pip-audit over locked dependencies
uv run poe up                  # start the postgres service
uv run poe down                # docker compose down
uv run poe migrate             # alembic upgrade head
uv run poe makemigration "describe the change"   # alembic revision --autogenerate -m

# Containers, from the repository root
docker compose run --rm app scrape artist <id>   # starts postgres + migrate first
docker compose run --rm migrate                  # alembic upgrade head only
```

## Architecture

Clean architecture. Dependencies point inwards: `domain` ← `app` ← `jobs` ← `infra` / `api` / `worker` /
`cli`; the composition root sits above the adapters it wires and the settings below them, `api` and
`worker` above that, and `cli`, which starts both, on top (contracts in `pyproject.toml`).
`domain` imports nothing from the rest of the project, and nothing in the library imports this package.

```
src/uyemanager/
  main.py                        Entry point: setup_logging(), get_console(), app()
  cli/
    app.py                       Root Typer app; global options; registers command groups
    runner.py                    run_with_context()/_discogs()/_bandcamp()/_catalog(): asyncio bridge + exit 1
    progress.py                  Rich adapter for the ProgressReporter port
    presentation/                Report renderers; `stops.py` says how to continue a stopped run
    callbacks/                   Option callbacks: --version/--authors, --include-groups
    commands/                    scrape, search, show, db, auth, library, task, backfill,
                                 discogs, bandcamp, catalog, worker, serve, completion
  api/
    main.py, serve.py            create_app() and its lifespan; uvicorn
    dependencies.py, dev_auth.py  Who is calling; the local demo login
    errors.py, problems.py       Every error to its status, as RFC 9457
    middleware.py, metrics.py, health.py
    openapi.py                   Exports the schema the client is generated from
    v1/                          One router module per resource; schemas/ has the wire models
  worker/
    serve.py, worker.py          Wiring and signals; the loops, and how they end
    slices.py, steps.py          One slice under its lease; a task -> its use case and clients
    outcomes.py                  How a slice ended -> what the queue is told
    builds.py                    Catalog builds under their lease
    leases.py, failures.py, alive.py  Heartbeats; errors in the log; the sign of life
  app/
    build_catalog.py             BuildCatalogUseCase — is a build due; read all sources, match, write
    catalog_content.py           Clusters -> catalog rows; stable ids (assign_ids)
    catalog_tracks.py            Track clusters -> catalog recordings
    decide.py                    ReviewMatchesUseCase / DecideMatchUseCase — match decisions
    deepen.py                    DeepenUseCase — full catalogue per owed artist, in slices
    library_status.py            What is stored, and what a deepen with the same options owes
    browse.py                    What the interface reads: collection, library, records, statistics
    backfill.py                  Backfill use cases, one per source — bounded replay of raw_payloads
    resume.py                    Stored-task validation and resume through the use cases
    queries.py                   SearchArtists / ShowArtist / ShowTask / Stats use cases
    task_scope.py                TaskScopedCatalogRepository — provenance decorator
    source_task_scope.py         The same for the Discogs and Bandcamp repositories
  domain/
    barcodes.py                  normalize_barcode (UPC-12 == EAN-13), shared with the catalog
    catalog.py, catalog_ports.py Catalog entities, links, decisions; store and decision ports
    matching.py, clustering.py, resolution.py  Pairwise rules, constrained union-find, their order
    track_matching.py            The same for tracks
    versions.py                  Title versions (live, remix, reissue)
    browse.py, browse_ports.py   Read models of the interface and the ports that fill them
    source_keys.py               `source:key` as the user types it; page URLs built from a key
    ports.py                     Ports of the application alone
  jobs/
    models.py, transitions.py    Jobs and steps; every change of state, and what follows from it
    goals.py, planner.py         What a goal takes, as data; a request -> the tasks of each source
    schedule.py, usage.py        When a repeat runs next; what the daily ceiling leaves
    settings.py                  ScanSettings — changed by the user while the worker runs
    ports.py                     Repositories and the unit of work of the queue
    manage.py                    ManageJobsUseCase — what the user does with jobs and settings
    work_queue.py                WorkQueue — what a worker does: claim, heartbeat, settle, recover
    builds.py, build_queue.py    When the catalog is built; asking for it, and the lease of a build
    notices.py, outbox.py        What the user is told in Telegram; sending it
    preview.py, preview_sources.py  Candidates and prices, asked of each source live
    status.py                    The sources, the queue and what needs the user, in few queries
  infra/
    db/                          engine, models, identity, mappers, per-capability repositories,
                                 repository_set, uow_base, uow, token_store, chunks and bulk
                                 (bulk writes)
    db/discogs/                  models (schema `discogs`, same Base), mappers, repository, uow
    db/bandcamp/                 models (schema `bandcamp`), mappers, repository, uow
    db/catalog/                  models (schema `catalog`), sources (reader), repository and
                                 tracks (build), differences (writes only what differs),
                                 decisions (review, match_decisions), uow
    db/curation/                 models (schema `curation`), repository, uow, the hidden subjects
                                 of scans
    db/jobs/                     models (schema `ops`), mappers, repository, uow
    db/browse/                   The queries of the interface: read-only, one state per request,
                                 keyset cursors (keyset.py)
    db/source_provenance.py      task_entities of the sources keyed by their own ids
    db/reset_stash.py            What `db reset` carries across: logins, match decisions, settings, the
                                 user's tags, notes and marks
    db/migrations.py             `upgrade head` from inside the program, under a lock
    keycloak.py                  Checks access tokens
    alerter.py                   Posts messages to tg-alerter
  core/
    settings.py                  DbSettings | ScrapeSettings, and Settings with the library's
    container.py                 Composition root: app_context(), discogs_/bandcamp_/catalog_/jobs_/
                                 preview_/api_context()
  utils/                         console, log, output, meta, format, emoji, progress, timing, misc
migrations/                      Alembic (async env.py)
docs/                            Data model, jobs, catalog, published views, the sources
Dockerfile                       Image of the `migrate`, `app` and `worker` services
```

All internal imports are **absolute**, using the `uyemanager.` or `uyecat.` prefix.

### Adding a command group

Create a file in `src/uyemanager/cli/commands/`, define a `Typer` app, export it from
`__init__.py`, then `app.add_typer(...)` in `src/uyemanager/cli/app.py`. Commands stay
synchronous and call `run_with_context(handler)` from `cli/runner.py`, which builds the
`AppContext` and maps `ScraperError` to exit code 1.

### Configuration via environment variables

All Pydantic `BaseSettings`, read from env vars and the `.env` of the working directory
(`server/.env`):

- Spotify API and scrape behaviour: `UYECAT_*` (`ApiSettings` in the library's `settings.py`, `ScrapeSettings` in `core/settings.py`)
- Messages to Telegram: `UYECAT_NOTIFY_*` (`NotifySettings`)
- Database: `UYECAT_DB_*` (`DbSettings`); `UYECAT_DB_BIND` is read by compose only
- Worker: `UYECAT_WORKER_*` (`WorkerSettings`); what the user changes while it runs is in `ScanSettings`
- API: `UYECAT_API_*` (`ServerSettings`; not the library's `ApiSettings`, which is Spotify's) and
  `UYECAT_KEYCLOAK_*` (`KeycloakSettings`)
- Discogs: `UYECAT_DISCOGS_*` (`DiscogsSettings`)
- Bandcamp: `UYECAT_BANDCAMP_*` (`BandcampSettings`)
- Console: `UYECAT_CONSOLE_*`
- Logging: `UYECAT_LOG_*`

`.env.example` documents every variable (of the console ones, only those worth setting) and is
where readers look them up, so keep the `NAME=value  # description` format.
`tests/core/test_env_example.py` checks names and defaults.

`get_settings()` and `get_console()` are `@cache`-decorated.

### Authorization

Two modes, chosen per command by `app_context(settings, auth=..., scopes=...)`:
`scrape`/`search`/`show`/`db`/`auth` run app-only (Client Credentials); `library` runs as the user
(Authorization Code with PKCE, no client secret). A user token also works for catalog endpoints,
so a deep library sweep needs one client, not two.

Scopes are declared per command and checked **eagerly in `app_context`**, before a task row
exists — a missing consent is not a failed scrape. So is the login itself, for `deepen` and its
resume, which need no scope. The token lives in `oauth_tokens` in the same database, which is why
containers need no extra plumbing, and `db reset` carries it across, together with
`catalog.match_decisions`, `ops.settings` and the schema `curation` (the user's own data, which, like
the decisions, cannot be rebuilt): they are copied to the schema `db_reset_stash` first and
restored from it, so a failed reset loses none (`infra/db/reset_stash.py`).
See [Authorization](docs/auth.md) before touching `user_auth.py`, `pkce.py` or `callback.py`
in the library.

### Catalog

`catalog build` reads the three source schemas, decides in memory (`domain/resolution.py`, pure)
and writes the rows that differ, in one transaction: readers never wait, and the result is that of a
build from nothing. It is offline and idempotent, and needs no rights but to read and write rows. It
does nothing when no source, decision or rule has changed; `--force` builds anyway. Two duties follow:
**raise `RULES_VERSION`** (`app/build_catalog.py`) when the same data gives another catalog, and put the
change trigger on every source table a build starts to read. See
[the catalog build](docs/agents/storage.md#the-catalog-build).

A wrong merge is worse than a missed one, so doubtful matches become `pending` links, which join nothing:
every query on a `*_links` table must filter `status <> 'pending'` (`track_links` alone has no such rows).

`match_decisions` is the user's data and cannot be rebuilt. The build only reads it, it names
source keys rather than catalog ids, and the pair is stored sorted (`MatchDecision.of`).
`catalog link|reject|undecide` write it; nothing changes in the catalog until the next build.

The views `catalog.artist_discography` (one row per artist and group) and
`catalog.label_discography` (one row per label, release and catalogue number) exist in migration
`ab1200000010` only. Each list is its own lateral subquery so that joins cannot multiply rows.

**Showing Discogs data.** The API terms limit showing data that lags the site by more than six hours.
By the owner's decision the web interface, a private service for one user, shows stored Discogs data
anyway, and the API behind it always says when what it gives was fetched. That holds for `catalog`
too, since its names and titles may come from Discogs. Nowhere else: not in `published` or `public`,
which other projects read, not on the command line (no `catalog artist|label` commands, and
`catalog review` shows a Discogs id and link only), and not in errors or logs. See
[Catalog](docs/catalog.md#discogs-data).

The `track*` tables are the exception, and are for display: `infra/db/catalog/tracks.py` fills them
from `spotify` and `bandcamp` alone and must never read `discogs` or the other `catalog` tables, whose
names may come from Discogs. It matches one artist at a time (`app/catalog_tracks.py`).
**Views in `published` may read only the `track*` tables**;
`tests/db/test_published.py` checks both. `published` is a contract with other projects: only add to
it, in a new migration (see [Published tracks](docs/published.md)).

### Jobs

[Jobs](docs/jobs.md) describes the model. What to keep when changing it:

- A step has the `kind`, `target` and `params` of a task, spelled as the use case's own `_new_task`, and
  is run by resuming that task. A param one of them gains must be planned too
  (`tests/jobs/test_planner.py` reads every step back).
- States change only through `jobs/transitions.py`. The state of a job is derived, never stored.
- Who changes a job locks the job, then its steps. A claim locks one step only. No session locks and no
  `LISTEN`: connections are shared between transactions.
- A new goal is an entry in `GOALS`, a branch in the planner and a migration of the CHECK on `ops.jobs`.
- An error stored on a step is shown, so it must not quote stored Discogs content (`describe_safely`).
  The name of a Discogs candidate comes from a live search and may be kept as the subject of the job.
- The worker never lets one step, source or build stop the others, and reports every request once. An error
  that may pass by itself says so with `ScraperError.transient`; the rest fails the step.
- `uyecat worker` started in `server/` works with the real database and tokens of `server/.env`. To try it,
  give it another database and made-up tokens from a directory without `.env`, as `tests/db/test_worker.py`
  does.
- Costs come from measurements. Where there are none the answer is `None`.
- A message to Telegram is written with the event it is about, under a key that names it, and holds no
  name from Discogs and no error text ([messages](docs/jobs.md#messages-to-the-user)).

### API

- A new router is a module in `api/v1/` with `router = APIRouter(prefix=..., tags=[...])`, added to the
  list in `api/v1/__init__.py`, which puts the login in front of it. Its wire models go in
  `api/v1/schemas/`: routes return them, never domain objects.
- The operation id is `<tag>-<function name>` (or `name=`), and the client calls it by that. Run
  `poe openapi` after a change.
- Routes hold no logic: they call a use case from `ApiContext` and translate. A new use case is wired in
  `api_context()`. Resources live as long as the server; nothing opens a context per request.
- Errors are raised as domain errors and mapped in `api/errors.py` alone.
- Every list takes a `limit` with an upper bound.
- No header, query string, token or key goes into a log or a response. One exception, by design:
  `spotify/player-token` answers with the access token of the Spotify login, never the refresh token
  ([the player](docs/auth.md#the-player)).
- What the client polls stays cheap: a few queries, none that grows with the catalog.

### Logging

`setup_logging()` bridges structlog through stdlib via `ProcessorFormatter`. Console output uses
`ConsoleRenderer` by default; `UYECAT_LOG_USE_JSON_FORMATTER=true` switches it to JSON.
File output is always JSON. Use `structlog.contextvars.bind_contextvars(...)` for request context.

## Tests

```
tests/                                      the application
  unit/             Pure logic: matching, clustering, barcodes, versions, layer dependencies
  app/              Use cases and the provenance decorator against in-memory fakes (fakes.py)
  jobs/             Planner, states, repeats, queue, builds and previews against in-memory fakes
  worker/           Outcomes, slices, loops and stopping against the same fakes
  db/               Real Postgres via testcontainers: repositories, identity, multisource,
                    task links, token store, migrations, end-to-end scrape, the use cases,
                    Discogs and Bandcamp walks, backfill, lock order, catalog build,
                    views and decisions, db reset, the job queue, the worker (in a process
                    of its own, with the sources of sources.py)
  api/              The application through httpx's ASGI transport: fake sources, an in-memory queue,
                    a realm that signs tokens
  cli/              CliRunner with the composition root patched to the fakes
  core/             Settings, .env.example, container wiring, logging under migrations
  utils/            Console, logging and output helpers
packages/uyecat/tests/uyecat_tests/         the library; its fakes and factories serve both
  spotify/          respx-mocked HTTP: auth, client, pagination, gateway
  discogs/          respx-mocked Discogs client, gateway and mappers
  bandcamp/         Bandcamp client, fetcher and page parser
  app/              AlbumFetcher and the choices over Bandcamp search hits
  unit/             refs, rate limiting, mappers, quota, stopping
  test_boundary.py  Every module imports without the application or a database
  fixtures/spotify/ Recorded API payloads, shaped from the OpenAPI schema
  fixtures/discogs/ Recorded Discogs responses
```

Database tests carry `pytest.mark.xdist_group("db")` and `addopts` sets `--dist loadgroup`, so they
all land on one xdist worker and share a single container.

## Type Checking

MyPy runs in strict mode over both packages and their tests. All new code must have complete type
annotations. Python 3.14+ union syntax (`X | Y`) is preferred over `Optional[X]`.
