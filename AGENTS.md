# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

A Typer CLI that collects music catalogs into a local PostgreSQL database: Spotify (artists,
releases, tracks, credits, your library), Discogs (artists and labels) and Bandcamp (accounts
and releases). `catalog build` links the same artists, labels and releases across the sources.

Distribution name: `uyecat` | Python package: `uyecat` | Entry point: `uyecat`

## Commands

This project uses [uv](https://docs.astral.sh/uv/) for package management.

```bash
# Install dependencies
uv sync --all-extras

# Run the CLI
uv run uyecat --help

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
  → `docker compose build` → pytest → pip-audit → `mkdocs build` → trivy (CRITICAL/HIGH CVE scan).

Database tests start a throwaway Postgres container via testcontainers, so the job needs Docker
(present on `ubuntu-latest`). `UYECAT_TEST_DB_URL` reuses an existing database instead.

`.github/workflows/release.yml` triggers on version tags (`v*`) and manual `workflow_dispatch`:
builds the site with `mkdocs build` and deploys to GitHub Pages. There is **no PyPI publish**.

Dependabot opens weekly PRs for pip packages and GitHub Actions (`.github/dependabot.yml`).

## Architecture

Clean architecture. Dependencies point inwards: `domain` ← `app` ← `infra` / `cli`.
`domain` imports nothing from the rest of the project.

```
src/uyecat/
  main.py                        Entry point: setup_logging(), get_console(), app()
  cli/
    app.py                       Root Typer app; global options; registers command groups
    runner.py                    run_with_context()/_discogs()/_bandcamp()/_catalog(): asyncio bridge + exit 1
    progress.py                  Rich adapter for the ProgressReporter port
    presentation/                Report renderers; `stops.py` says how to continue a stopped run
    callbacks/                   Option callbacks: --version/--authors, --include-groups
    commands/                    scrape, search, show, db, auth, library, task, backfill,
                                 discogs, bandcamp, catalog, completion
  app/
    albums.py                    AlbumFetcher — album ids to stored albums and tracks
    scrape_artist.py             ScrapeArtistUseCase — orchestration only
    scrape_label.py              ScrapeLabelUseCase — search candidates, confirm, store
    scrape_discogs.py            ScrapeDiscogsUseCase — listing, masters' editions, releases
    scrape_bandcamp.py           ScrapeBandcampUseCase — account, listing, releases via the ports
    bandcamp_search.py           Pure choices over search hits: which account, which releases
    build_catalog.py             BuildCatalogUseCase — read all sources, match, replace the catalog
    catalog_content.py           Clusters -> catalog rows; stable ids (assign_ids)
    catalog_tracks.py            update_tracks — match tracks artist by artist, settle their ids
    decide.py                    ReviewMatchesUseCase / DecideMatchUseCase — match decisions
    scan_library.py              ScanLibraryUseCase — one source per task, snapshot-gated
    deepen.py                    DeepenUseCase — full catalogue per owed artist, in slices
    library_status.py            What is stored, and what a deepen with the same options owes
    backfill.py                  Backfill use cases, one per source — bounded replay of raw_payloads
    quota.py                     Files an exhausted quota under its endpoint group
    resume.py, tasks.py          Stored-task validation and shared task lifecycle
    stop.py                      StopController/RunLimits — cooperative stopping and budgets
    queries.py                   SearchArtists / ShowArtist / ShowTask / Stats use cases
    task_scope.py                TaskScopedCatalogRepository — provenance decorator
    source_task_scope.py         The same for the Discogs and Bandcamp repositories
    dto.py, progress.py          ScrapeRequest/ScrapeReport; NullProgressReporter
  domain/
    models.py                    Frozen slotted dataclasses and StrEnums
    ports.py                     Narrow repository, gateway, decoder, and progress protocols
    harvest.py, labels.py        Derived payload data and pure label normalization
    discogs.py, discogs_ports.py Discogs entities and repository/unit-of-work protocols
    bandcamp.py, bandcamp_ports.py Bandcamp entities; BandcampFetcher/BandcampParser contracts
    barcodes.py                  normalize_barcode (UPC-12 == EAN-13), shared with the catalog
    catalog.py, catalog_ports.py Catalog entities, links, decisions; store and decision ports
    matching.py, clustering.py, resolution.py  Pairwise rules, constrained union-find, their order
    track_matching.py            Which source tracks are one recording; one artist at a time
    normalization.py, versions.py Comparison keys for names; title versions (live, remix, reissue)
    source_keys.py               `source:key` as the user types it; page URLs built from a key
    errors.py                    ScraperError hierarchy
  infra/
    spotify/                     auth (app-only), user_auth + pkce + callback (PKCE),
                                 token_endpoint, client, pagination, parsing, schemas, mappers,
                                 gateway (catalog), library_gateway (/me/*), refs,
                                 decoder (backfill), labels (label search query)
    http/                        RetryingHttpClient (Spotify, Discogs); RetryPolicy and
                                 AsyncTokenBucket (every source)
    discogs/                     client (token, 429/5xx), schemas, mappers, gateway, errors
    bandcamp/                    client, fetcher, parser, cookies, trawl (optional fallback),
                                 factory.open_bandcamp
    db/                          engine, models, identity, mappers, per-capability repositories,
                                 repository_set, uow_base, uow, token_store, chunks and bulk (bulk writes)
    db/discogs/                  models (schema `discogs`, same Base), mappers, repository, uow
    db/bandcamp/                 models (schema `bandcamp`), mappers, repository, uow
    db/catalog/                  models (schema `catalog`), sources (reader), repository (build),
                                 tracks (difference writes), decisions (review, match_decisions), uow
    db/source_provenance.py      task_entities of the sources keyed by their own ids
    db/reset_stash.py            What `db reset` carries across: logins and match decisions
  core/
    settings.py                  ApiSettings | DbSettings | ScrapeSettings | DiscogsSettings | BandcampSettings
    container.py                 Composition root: app_context(), discogs_/bandcamp_/catalog_context()
  utils/                         console, log, output, meta, format, emoji, progress, misc
migrations/                      Alembic (async env.py)
docker/Dockerfile, compose.yaml
```

All internal imports are **absolute**, using the `uyecat.` prefix.

### Adding a command group

Create a file in `src/uyecat/cli/commands/`, define a `Typer` app, export it from
`__init__.py`, then `app.add_typer(...)` in `src/uyecat/cli/app.py`. Commands stay
synchronous and call `run_with_context(handler)` from `cli/runner.py`, which builds the
`AppContext` and maps `ScraperError` to exit code 1.

### Configuration via environment variables

All Pydantic `BaseSettings`, read from env vars and `.env`:

- Spotify API and scrape behaviour: `UYECAT_*` (`ApiSettings`, `ScrapeSettings`)
- Database: `UYECAT_DB_*` (`DbSettings`); `UYECAT_DB_BIND` is read by compose only
- Discogs: `UYECAT_DISCOGS_*` (`DiscogsSettings`)
- Bandcamp: `UYECAT_BANDCAMP_*` (`BandcampSettings`)
- Console: `UYECAT_CONSOLE_*`
- Logging: `UYECAT_LOG_*`

`.env.example` documents every variable (of the console ones, only those worth setting);
`docs/gen_config_page.py` turns it into the docs Configuration page, so keep the
`NAME=value  # description` format. `tests/core/test_env_example.py` checks names and defaults.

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
`catalog.match_decisions`: both are copied to the schema `db_reset_stash` first and restored from it,
so a failed reset loses neither (`infra/db/reset_stash.py`).
See `docs/auth.md` before touching `user_auth.py`, `pkce.py` or `callback.py`.

### Spotify API constraints

The live OpenAPI schema marks the batch endpoints (`GET /artists`, `/albums`, `/tracks`),
`/artists/{id}/top-tracks`, `/related-artists`, `/audio-features`, `/audio-analysis`,
`/recommendations`, `/markets` and `/browse/*` as deprecated, plus many individual fields
(`artist.genres`, `artist.popularity`, `artist.followers`, `album.label`, `track.popularity`,
`track.preview_url`, `*.available_markets`). They still answer for this app, so
`UYECAT_ALLOW_DEPRECATED` defaults to `true` (batch forms: over 10x fewer requests, ~4x faster) with
automatic fallback to the singular endpoints on the first 403/410. Set it to `false` for strict
mode; the stored result is identical. Deprecated *fields* are always stored when present. See
`docs/spotify_api.md` before touching `infra/spotify/`.

All HTTP goes through `SpotifyHttpClient`. It shares `RetryingHttpClient` (`infra/http/client.py`)
with Discogs: the token bucket, the concurrency limit and retries (429 `Retry-After`, 5xx backoff,
one 401 refresh) live there, authorization and the error classes in the subclass.

### Incremental sweeps and stopping

A sweep must survive a rate limit measured in a rolling 30-second window, so nothing assumes one
run finishes. `library playlists` and `library deepen` resume by re-running the same command;
`scrape artist|label` resume with `task resume`; the other library sweeps start over. There is no
cursor: `album_completions` records per `AlbumProfile` when an album was last stored in full, and
`completed_albums(..., since)` is what a walk skips (`deepen` passes its stale cutoff, a resumed
task its own start, a new scrape nothing). A skipped album still gets its `artist_albums` edge and
its provenance (`link_stored_albums`). Before the first batch of real work `check_after` lets a
budget pass, or a slice smaller than the listing would never advance.

`playlists.items_snapshot_id` records the snapshot whose items are actually stored, written only
by `mark_playlist_items_fetched` in the same transaction as `replace_playlist_tracks`. Comparing
against `playlists.snapshot_id` instead would be wrong: that is written when the playlist is
merely *seen*, so a run that died straight after would mark it done forever. `--force` bypasses
the gate, except for playlists whose `items_fetched_at` is no earlier than the start of the task being
resumed. So a stopped `--force` or `deepen --stale-after 0` goes on by `task resume`, not by re-running.

The allowance is a **rolling 24-hour window, per endpoint group** — verified twice against
the same exhaustion, both `Retry-After` values pointing at the same second, while other
groups served normally. Nothing reports what is left, so a refusal is the only evidence:
`QuotaExhaustedError` carries `endpoint` and `resets_at`, `app/quota.py` files it
under its first path segment, and `rate_limits` keeps the newest per group for
`library status`. Messages name the moment, never a duration.

`ScrapeArtistUseCase` re-raises `QuotaExhaustedError` ahead of its general `except
ScraperError`, on purpose: swallowing it into a failed report told callers the *artist* was
at fault, and `deepen` would then grind through every remaining candidate against a spent
quota. It is raised only to a caller that passes `parent_id`; a child task resumed by itself ends
`partial`, whatever its stored `parent_id` says.

`StopController` (`app/stop.py`) carries a stop request — SIGINT/SIGTERM from
`cli/runner.py`, an exhausted quota, or a spent `RunLimits` budget — and use cases consult it
**between** units of work, never inside one. A stopped run closes its task as `partial` with its
counters; `failed` exits 1, `partial` exits 0, because committed work plus a repeatable command
is not an error. `QuotaExhaustedError` (domain) is what lets the application layer tell "the
allowance is spent" from "the request was wrong" without importing infrastructure.

Budgets are checked here rather than raised from the client so they can never truncate an item;
the request count comes through the narrow `RequestMeter` port, which `SpotifyHttpClient`
satisfies structurally.

`DeepenUseCase` counts and pages artists with SQL queries over `task_entities` joined to credit
position. A fixed stale cutoff and upper artist id bound keep each attempt bounded while allowing
deepening to run days later, from any source, in slices. Tasks with a `parent_id` are not sources:
an artist seen only while deepening another is never owed, or every run would add to the queue.

### Labels

There is no label entity in the API and no `label` filter in the OpenAPI schema, so
`scrape label` is search-based and gated behind `UYECAT_ALLOW_UNDOCUMENTED`
(default **false** — stricter than `ALLOW_DEPRECATED`, because this is absent from the
schema rather than merely marked in it).

Search hits are simplified albums with no `label`, so they are candidates: each is fetched
in full and confirmed against the real field. Confirmed albums are linked `member`, rejected
ones `discovered` — both stored, since both were paid for. Search paging runs to the first empty page:
Spotify's `total` is a lower bound that grows as you page and `next` is null on a first page
with more behind it, so neither may be branched on — `SearchPage` deliberately carries no
count. Hitting the 1000-offset cap sets `truncated` (also an attempt counter of the task), and
narrowing is the operator's job via `--year`.
Comparison goes through `normalize_label` (`domain/labels.py`), which folds
spellings without dropping distinguishing words. See `docs/spotify_api.md`.

`AlbumFetcher` takes an album's tracks from the album payload itself when `tracks_total`
says the inline page is complete (98.8% of albums), and pages `/albums/{id}/tracks` only for
the rest — the two sources return the same `SimplifiedTrack`, so the request bought nothing.
Those tracks get no `raw_payloads` row; the album's own stored response holds them, which is
what `backfill` re-derives them from.

The size of an artist comes from `catalog_shape()` — `artist_albums` of the artists walked, in the
release groups asked for — never from a constant: the one that used to be there made a weeks-long run
look trivial. `requests_per_artist` (`app/queries.py`) prices it: the artist, one or more pages per
group, the albums (batches of 20, or one by one without `UYECAT_ALLOW_DEPRECATED`), and the per-track
reads if asked for. When nothing has been walked in those groups the estimate is `None` and the CLI
prints a dash.

`DeepenRequest.fetch_full_tracks` defaults to **False** where `ScrapeRequest` defaults to
True: the per-track read buys only ISRC and popularity and costs five times the rest of an
album. See `docs/spotify_api.md` for the measurements behind both.

`AlbumFetcher` (`app/albums.py`) is the shared half: an artist walk and a label
search differ only in where the album ids come from, so everything after that — batched
album reads, track lists, the optional per-track ISRC fetch — lives there. Persistence does
not, because an artist walk records `artist_albums` edges and a label search has none.
It also steps over albums that cannot be read: a failed batch is re-read one album at a time, an
album is stored whole or counted in `albums_failed`, and `MAX_CONSECUTIVE_FAILURES` in a row raise.
The row (`FailureStreak`) belongs to the use case, so a deepen run counts it across artists. An
artist with `albums_failed` gets no `catalog_completions` row; one with only `*_missing` does.

### Identity and multi-source

One Postgres schema per source (`spotify`, `discogs`, `bandcamp`) plus `catalog`, which links them,
and `published`, the views other projects read;
enum types, `alembic_version` and the `blue_tracks` view (read by a sibling project) stay in
`public`. Raw SQL must schema-qualify. **Never connect `public.blue_tracks`, or anything else in
`public`, to `catalog`**: that would display Discogs data through the sibling project.

In `spotify`, primary keys are surrogate `bigserial`; provider ids live in `*_external_ids` with
`UNIQUE(source, external_id)` and `UNIQUE(entity_id, source)`. Only Spotify data goes there: the
other sources have tables keyed by their own ids, and cross-source matching happens in `catalog`.

The internal id is **through-going**: domain entities carry `id: int | None`, `None` until stored
and always set on reads. Writes key off `SourceId`, never `id` — it is all the API gives us.
`infra/db/identity.py` resolves provider ids to internal ones, batched and cached per
unit of work; it mints a stub row (`is_stub = true`, empty name) for ids it has not seen. Adding an
entity type means one line in its `REGISTRY`. Every lookup and cache key includes the source;
two providers can use the same external id for different entities.

`isrc`/`upc`/`ean` stay ordinary columns: an ISRC identifies a recording, so two tracks can share
one and it cannot serve as an identity.

### Discogs storage

Schema `discogs`, same declarative `Base` as Spotify (tables set `schema` explicitly), Discogs'
own integer ids as primary keys. An artist/label/master/release first seen as a reference is a
stub (`is_stub`, `fetched_at IS NULL`); stubs are written with `ON CONFLICT DO UPDATE ... WHERE
is_stub`, so they never overwrite a fetched row, while a full write always replaces one. Release
children are keyed by position, not entity id; reference ids of 0 are stored as NULL with the name
kept. `sync_state` + `release_listings` make a walk resumable: `unfetched_release_ids` is a join
of listed releases that are still stubs. `SqlWriteBase` is the Spotify-free base of the
repositories; `SqlRepositoryBase` adds identity on top. See `docs/data_model.md`.

### Discogs collection

`discogs artist|label <id>` (`app/scrape_discogs.py`) has three resumable queues, each committed
in small pieces: the listing (`sync_state.next_page`), masters whose editions are not all listed
(`masters.versions_next_page`), and listed releases still stubs. A finished run has empty queues,
so re-running costs no requests; `--refresh` restarts the first two queues to find what is new, and
`--force` also stamps `sync_state.refetch_before`, which makes every listed release due again. Both
are resumable. An artist listing item of type `master` is a master, not an edition: its editions
come from `/masters/{id}/versions` and only those are stored as releases (master and release ids are
separate spaces). That progress belongs to the master, not to the target, so `link_known_editions`
lists for this target what other walks have read. A 404 on a release or master sets `gone_at` and it
is not asked again until `--force`. A 404 in the middle of a listing closes it and the run ends
`partial` with `listing_pages_missing`. Only role `Main` is collected unless `--all-roles`. Each run
is a task in `ops.tasks`; `discogs.sync_state` is only the bookmark. Discogs refuses anonymous
requests, so `discogs_context` fails without a token, before a task exists; pass `needs_token=False`
for offline work. Discogs data is stored, never displayed; see `docs/discogs_api.md`.

### Catalog

`catalog build` reads the three source schemas, decides in memory (`domain/resolution.py`, pure)
and, in one transaction, updates the `track*` tables and replaces every other `catalog` table but
`match_decisions`. It is offline and idempotent. A wrong merge is worse than a missed one, so doubtful
matches become `pending` links, which join nothing: every query on a `*_links` table must filter
`status <> 'pending'` (`track_links` alone has no such rows).

`match_decisions` is the user's data and cannot be rebuilt. The build only reads it, it names
source keys rather than catalog ids, and the pair is stored sorted (`MatchDecision.of`).
`catalog link|reject|undecide` write it; nothing changes in the catalog until the next build.

The views `catalog.artist_discography` (one row per artist and group) and
`catalog.label_discography` (one row per label, release and catalogue number) exist in migration
`ab1200000010` only. Each list is its own lateral subquery so that joins cannot multiply rows.

**Stored Discogs data is never displayed**, because the API terms forbid showing data more than six
hours behind the site. This covers `catalog` too, since its names and titles may come from Discogs.
So there are no `catalog artist|label` commands, `catalog review` shows a Discogs id and link only,
and `describe` in `infra/db/catalog/decisions.py` has no query for Discogs. Keep it that way in
text, JSON, errors and logs. See `docs/catalog.md`.

The `track*` tables are the exception, and are for display: `infra/db/catalog/tracks.py` fills them
from `spotify` and `bandcamp` alone and must never read `discogs` or the other `catalog` tables, whose
names may come from Discogs. It matches one artist at a time (`app/catalog_tracks.py`) and writes only
rows that differ. **Views in `published` may read only the `track*` tables**;
`tests/db/test_published.py` checks both. `published` is a contract with other projects: only add to
it, in a new migration (see `docs/published.md`).

### Persistence

Native PG enums. Parents are upserted with
`ON CONFLICT DO UPDATE`; child collections (images, copyrights, credits, markets, genres) are
deleted and re-inserted for the parents being written. Rows shared between runs go out sorted by
their key (`_upsert`, `_insert_stubs`, `IdentityResolver`): two runs storing the same artists in different orders
would deadlock otherwise. Collaborator placeholders use
`ON CONFLICT DO UPDATE ... WHERE is_stub`, so they never overwrite a fully scraped artist. `raw_payloads` keeps the
verbatim JSON, and `uyecat backfill` replays it through the current mappers with no API
calls — that is what the table is for, so prefer improving a mapper plus a backfill over re-scraping.
Raw rows carry their source and a stable `row_id`; backfill pages by `(fetched_at, row_id)` and
commits each page independently while preserving the original fetch timestamp. The Discogs and
Bandcamp replays page by `row_id` and skip rows fetched after their payload; the Discogs one reads
responses through the `DiscogsPayloadDecoder` port (`infra/discogs/gateway.py`). `merge`
(`domain/harvest.py`) folds a page into one `Derived`, which must store exactly what replaying its
payloads one by one would: `tests/db/test_spotify_backfill.py` compares the two. A backfill overwrites
rows newer than their payloads (left by a run with raw payloads off) and must not compare `fetched_at`:
simplified albums move it too, so full payloads would be skipped and new columns stay empty.

`album_tracks` has every album that lists a track; read an album's tracks from there. One track id can
be on several albums (relinking, copies), and `tracks.album_id` is only the one it was last written
with, which `blue_tracks` reads. `upsert_tracks` writes the links, and they accumulate: no payload but a
whole album is a complete list, and markets differ. `merge` folds the versions of a track into one, so
it carries their links apart, in `Derived.album_tracks`.

A track embeds a *simplified* album (no `label`, `popularity`, `copyrights`, `external_ids`).
Those go through `upsert_album_stubs`, whose row dict omits the unknown columns so `_upsert` leaves
them alone; writing one through `upsert_albums` would null them out on a fully fetched album.
See `docs/data_model.md`.

### Tasks and provenance

`ops.tasks` is the job record of every source: `source`, `kind`, `target`, and a `params` JSONB
holding everything kind-specific. A CHECK allows the pairs in `TASK_KINDS` (`domain/models.py`), so a
new kind needs both and a migration. `parent_id` links deepening to its child artist scrapes.

The lifecycle (`app/tasks.py`) works on the narrow `TaskUnitOfWork` port, so every unit of work has
`tasks`. `TaskRun` holds the counters of a Discogs or Bandcamp attempt: stage them, then
`run.commit(uow)` writes them with the data. Never report the working counters, only the task's.
`catalog build` writes its task in transactions of its own, or a failed build would leave no trace.
Outside Spotify an unexpected exception is stored by type only (`describe_safely`): its text may
quote stored Discogs content. The engine's `hide_parameters` and the Discogs schemas'
`hide_input_in_errors` keep values out of logged SQL and validation errors, though the detail
Postgres itself adds to an error can still name a row. `task resume` picks the context by `source`; `--force` restarts a
listing once per task (the `listing_restarted` counter), not once per attempt. Queries for
`deepen` and `library status` filter on `source = 'spotify'`, since kinds are shared.

Each source schema has a `task_entities`. It records which task saw which entity, with a `role` (`target` / `member` /
`discovered`) and `added_at` where the provider supplies it. `member` is what replaces a
`saved_tracks` table. Roles only ever get more specific, so link ordering cannot demote one.

**It accumulates and is never rewritten**:
writes are `ON CONFLICT … DO UPDATE SET last_seen_at` only, it takes no part in the
delete-then-insert used for child collections, and the only removal is the cascade from deleting
the task. This rule is the point of the feature — see the docstring on `TaskEntityRow`.

Provenance is applied by `TaskScopedCatalogRepository` (`app/task_scope.py`), a decorator
over the `CatalogRepository` port. `SqlAlchemyUnitOfWork` wraps the repository in it whenever the
factory is given a `task_id`, so any use case that calls `upsert_*` gets provenance without knowing
the decorator exists — that is how future task kinds inherit it for free. Delegation is spelled
out method by method rather than proxied, so mypy catches a port method the decorator forgot.
`app/source_task_scope.py` does the same for Discogs and Bandcamp; the catalog links nothing.

Migrations are hand-checked after autogeneration: Alembic does not emit `DROP TYPE` for enums, so
the initial migration drops them explicitly in `downgrade()` via its `ENUM_TYPES` tuple. `tests/db/test_migrations.py` runs
`alembic check` to catch model/migration drift. It does not see views: change one in a new migration
and test its rows (`tests/db/test_catalog_views.py`). A new schema must be added to
`MANAGED_SCHEMAS` in `migrations/env.py`. `db downgrade` below `ab1200000009` drops the match
decisions; only `db reset` carries them across. Below `ab1200000011` it refuses while other sources
have tasks, and below `ab1200000016` while `bandcamp artist|label` tasks exist; `db reset` lifts both
through `Config.attributes`, which no command line can set.

### Logging

`setup_logging()` bridges structlog through stdlib via `ProcessorFormatter`. Console output uses
`ConsoleRenderer` by default; `UYECAT_LOG_USE_JSON_FORMATTER=true` switches it to JSON.
File output is always JSON. Use `structlog.contextvars.bind_contextvars(...)` for request context.

## Tests

```
tests/unit/         Pure logic: refs, rate limiting, mappers, matching, layer dependencies
tests/spotify/      respx-mocked HTTP: auth, client, pagination, gateway
tests/app/  Use cases and the provenance decorator against in-memory fakes (fakes.py)
tests/db/           Real Postgres via testcontainers: repositories, identity, multisource,
                    task links, token store, migrations, end-to-end scrape, the use cases,
                    Discogs and Bandcamp walks, backfill, lock order, catalog build,
                    views and decisions, db reset
tests/discogs/      respx-mocked Discogs client, gateway and mappers
tests/bandcamp/     Bandcamp client, fetcher and page parser
tests/utils/        Console, logging and output helpers
tests/cli/          CliRunner with the composition root patched to the fakes
tests/core/         Settings, .env.example, container wiring, logging under migrations
tests/fixtures/spotify/  Recorded API payloads, shaped from the OpenAPI schema
```

Database tests carry `pytest.mark.xdist_group("db")` and `addopts` sets `--dist loadgroup`, so they
all land on one xdist worker and share a single container.

## Type Checking

MyPy runs in strict mode over `src/` and `tests/`. All new code must have complete type
annotations. Python 3.13+ union syntax (`X | Y`) is preferred over `Optional[X]`.
