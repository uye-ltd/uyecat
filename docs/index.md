# uyecat

Collect music catalogs into a local PostgreSQL database: Spotify (artists, releases, tracks,
credits, your library), Discogs (artists and labels) and Bandcamp (accounts and releases).
`catalog build` links the same artists, labels and releases across the sources.

Built on [Typer](https://typer.tiangolo.com/) with Rich output, structlog logging, Pydantic
Settings, SQLAlchemy 2.0 (async) + Alembic, and httpx.

!!! note "Attribution"
    Catalog data comes from the Spotify Web API. Content is © Spotify and its licensors; attribute
    it to Spotify wherever you surface it, and do not use it to train machine learning models. See
    the [Spotify Developer Terms](https://developer.spotify.com/terms).

## Start here

- [Getting Started](getting_started.md) — credentials, first scrape, inspecting the result.
- [Authorization](auth.md) — signing in, for the `library` commands.
- [Data Model](data_model.md) — what lands in PostgreSQL and how re-runs stay idempotent.
- [Catalog](catalog.md) — linking artists, labels, releases and tracks across sources.
- [Published tracks](published.md) — the views other projects read.
- [Spotify API Notes](spotify_api.md) — deprecations, rate limits, market behaviour.
- [Discogs API Notes](discogs_api.md) — limits, terms, how a walk resumes.
- [Bandcamp](bandcamp.md) — collecting accounts and releases, choosing an account by name.
- [Configuration](configuration.md) — every environment variable.
- [API Reference](reference/index.md) — generated from the source.

## Commands

| Command | Purpose |
|---------|---------|
| `scrape artist <id\|uri\|url\|name>` | Walk an artist's releases and tracks into Postgres |
| `scrape label <name>` | A label's albums, confirmed against each album's own `label` |
| `library followed` | Artists you follow |
| `library saved-tracks` | Your Liked Songs, with their albums and artists |
| `library saved-albums` | Your saved albums |
| `library playlists` | Your playlists and their contents (`--owned-only` to skip followed ones) |
| `library playlist <ref>` | One playlist, yours or anyone's |
| `library deepen` | Walk the full catalog of artists your library already pointed at |
| `library status` | What is stored and what `library deepen` with the same options still owes; no API calls |
| `auth login` / `status` / `logout` | Authorize this machine (PKCE) |
| `search artist <query>` | Look up artists in the Spotify catalog; writes nothing |
| `discogs artist <id>` / `discogs label <id>` | Releases of an artist or a label from Discogs |
| `discogs search artist\|label <query>` | Live Discogs search: ids, titles, year, country; writes nothing |
| `bandcamp account <url>` / `bandcamp release <url>` | A band or label's listing and releases, or one album or track URL |
| `bandcamp artist <name>` / `bandcamp label <name>` | Search Bandcamp by name for an artist or label and collect its releases |
| `bandcamp search artist\|label <query>` | Search Bandcamp accounts live; prints ids and URLs, writes nothing |
| `bandcamp status` | Local account/listing summary: listed, fetched, stubs, gone and listing progress |
| `show artist <id\|name>` | Print a stored artist, its releases and the tasks that found it |
| `task list` | Task history of every source, paginated; filter with `--source`, `--kind`, `--status`, … |
| `task show <uuid>` | One task: its parameters, counters and the entities it found |
| `task resume <uuid>` | Continue an incomplete task with the same UUID; needs only its own source's credentials |
| `show stats` | Row counts per table and the most recent scrape tasks |
| `backfill` | Replay stored API responses through the current mappers (`--source spotify\|discogs\|bandcamp`); no API calls |
| `catalog build` | Link the same artists, labels and releases across the sources; offline, prints counters |
| `catalog review` | Suggested matches awaiting your word (`--kind`, `--limit`); Discogs as ids and links only |
| `catalog link\|reject <kind> <source:key> <source:key>` | Say that two records are the same, or are not; applied by the next build |
| `catalog undecide <kind> <source:key> <source:key>` | Forget such a decision |
| `db upgrade` / `downgrade` / `current` / `reset` | Alembic wrappers; `reset` keeps your login and match decisions |
| `completion install` / `show` | Shell completion |

Sweeps are incremental and interruptible. A playlist whose `snapshot_id` has not changed
since its items were stored is skipped, so re-running the same command after an interrupted
sweep continues where it stopped instead of paying for the library again; `--force` re-reads
everything. `--max-playlists`, `--max-artists` and `--max-requests` cut a run down to a slice,
and Ctrl-C or an exhausted quota ends the task as `partial` with its counters recorded rather
than killing it mid-playlist. Re-running continues `library playlists` and `library deepen`;
`scrape artist` and `scrape label` continue with `task resume <id>`, which skips the albums the
task has already stored. So do `library playlists --force` and `library deepen --stale-after 0`,
which would start over if run again. The other library sweeps are cheap and start over.

Walking each artist's full catalog is `library deepen`, a separate command because it is the
slow half: tens of thousands of requests for a large library. It picks its artists by querying
provenance (`--from saved-albums`, `--artists primary|all`) and skips anyone fetched within
`--stale-after` days, which is what makes repeated runs add up. `library status` sizes the job
first.

Global options: `--output-format text|json`, `--verbose`, `--version`, `--authors`.

## Architecture

```
src/uyecat/
  cli/             Typer commands, Rich rendering, async bridge
  app/             Use cases: scraping, library sweeps, catalog build, queries
  domain/          Entities, ports (Protocols), errors — no I/O, no frameworks
  infra/
    http/          Pacing and retries shared by the API clients
    spotify/       Auth, client, pagination, schemas, gateways
    discogs/       Client, schemas, gateway
    bandcamp/      Client, fetcher, page parser
    db/            SQLAlchemy models, repositories, unit of work
  core/            Settings and the composition root
  utils/           Console, logging, output formatting
migrations/        Alembic (async)
```

Dependencies point inwards: `domain` ← `app` ← `infra`/`cli`.
