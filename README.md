# uyecat

Collect music catalogs into a local PostgreSQL database: Spotify (artists, releases, tracks,
credits, your library), Discogs (artists and labels) and Bandcamp (accounts and releases).
`catalog build` links the same artists, labels and releases across the sources.

Built on [Typer](https://typer.tiangolo.com/) with Rich output, structlog logging, Pydantic
Settings, SQLAlchemy 2.0 (async) + Alembic, and httpx.

> Catalog data comes from the **Spotify Web API**. Content is © Spotify and its licensors; attribute
> it to Spotify wherever you surface it, and do not use it to train machine learning models. See the
> [Spotify Developer Terms](https://developer.spotify.com/terms).

## Quick start

### 1. Create a Spotify app

1. Open the [Developer Dashboard](https://developer.spotify.com/dashboard) → **Create app**.
2. Set a **Redirect URI** of `http://127.0.0.1:8888/callback`. The Client Credentials flow used
   here never redirects, but the dashboard requires at least one. Never use `localhost` or a
   wildcard.
3. Select **Web API** under *Which API/SDKs are you planning to use*.
4. Copy the **Client ID** and **Client secret** from Settings.

### 2. Configure

```bash
cp .env.example .env
# fill in UYECAT_CLIENT_ID and UYECAT_CLIENT_SECRET
```

The `discogs` commands also need `UYECAT_DISCOGS_TOKEN`, a personal access token from
[discogs.com/settings/developers](https://www.discogs.com/settings/developers).

`.env` is git-ignored. Every setting is documented in [`.env.example`](.env.example).

### 3. Authorize (only for `library` commands)

The public catalog needs nothing. Reading **your own library** does:

```bash
uv run uyecat auth login --scope user-follow-read --scope user-library-read
```

Run that on your own machine — it opens a browser and catches the redirect locally. The token is
stored in Postgres, so containers pick it up with no extra plumbing. See [docs/auth.md](docs/auth.md).

### 4. Run

Everything in containers:

```bash
docker compose run --rm app scrape artist 4Z8W4fKeB5YxbusRsdQVPb
docker compose run --rm app show artist 4Z8W4fKeB5YxbusRsdQVPb
docker compose run --rm app show stats
```

`docker compose run` starts Postgres and applies migrations first, so no extra step is needed.

Locally, against the containerised database only:

```bash
uv sync --all-extras
docker compose up -d postgres
uv run uyecat db upgrade
uv run uyecat scrape artist "Radiohead"
```

## Commands

| Command | Purpose |
|---------|---------|
| `scrape artist <id\|uri\|url\|name>` | Walk an artist's releases and tracks into Postgres |
| `scrape label <name>` | A label's albums, confirmed against each album's own `label` |
| `discogs artist <id>` | An artist's releases from Discogs (Main role; masters expand to all editions) into the `discogs` schema |
| `discogs label <id>` | A label's releases from Discogs |
| `discogs search artist\|label <query>` | Live Discogs search: ids, titles, year, country; writes nothing |
| `bandcamp account <url>` / `bandcamp release <url>` | A band or label's listing and releases, or one album or track URL |
| `bandcamp artist <name>` / `bandcamp label <name>` | Search Bandcamp by name and collect the account plus an artist's releases across other accounts |
| `bandcamp search artist\|label <query>` | Search Bandcamp accounts live; prints ids and URLs, writes nothing |
| `bandcamp status` | Local account/listing summary: listed, fetched, stubs, gone and listing progress |
| `library followed` | Artists you follow |
| `library saved-tracks` | Your Liked Songs, with their albums and artists |
| `library saved-albums` | Your saved albums |
| `library playlists` | Your playlists and their contents (`--owned-only` to skip followed ones) |
| `library playlist <ref>` | One playlist, yours or anyone's |
| `library deepen` | Walk the full catalog of artists your library already pointed at |
| `library status` | What is stored and what `library deepen` with the same options still owes; no API calls |
| `auth login` / `status` / `logout` | Authorize this machine (PKCE) |
| `search artist <query>` | Look up artists in the Spotify catalog; writes nothing |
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

Discogs runs follow the same rules: re-running continues, a finished run costs no requests,
`--refresh` finds what is new, `--force` restarts and refetches, `--max-requests` / `--max-releases` cut a run to a slice and
Ctrl-C stops cleanly. A stopped `--refresh` or `--force` run goes on with `task resume <id>`, since
running it again starts over. `discogs artist` collects only the `Main` role unless `--all-roles` is
given. Their output is counters and ids: stored Discogs data is never displayed (see
`docs/discogs_api.md`).

Bandcamp runs follow the same rules: `bandcamp account <url>` reads the account, its `/music`
listing and each listed release into the `bandcamp` schema, and `bandcamp release <url>` reads
one album or track. `bandcamp artist <name>` searches accounts, walks the artist's own account
and also fetches matching albums and standalone tracks from other accounts; `bandcamp label
<name>` resolves a label account by name and walks its whole listing. The fetcher and parser
live in `infra/bandcamp/`; see `docs/bandcamp.md`.

To bring the sources together, work in this order: collect, `catalog build`, `catalog review`,
`catalog link` or `reject`, then `catalog build` again. The result is the `catalog` schema with the
views `catalog.artist_discography` and `catalog.label_discography`. They hold Discogs data, so they
are for queries inside the database and no command prints them (see `docs/catalog.md`). The build also
merges copies of Spotify and Bandcamp tracks into recordings, which other projects read through the
schema `published` (see `docs/published.md`).

Global options: `--output-format text|json`, `--verbose`, `--version`, `--authors`.

Useful `scrape artist` flags:

- `--market DE` — override the configured market; `--market ""` sends none.
- `--include-groups album,single` — narrow which release groups are walked.
- `--no-tracks` — stop at releases.
- `--no-full-tracks` — skip the extra `GET /tracks/{id}` per track (drops ISRC and popularity).
- `--dry-run` — resolve the artist and count releases without writing anything.

## What gets stored

Fully normalised tables (`artists`, `albums`, `tracks` plus images, copyrights, credits, markets and
genres, playlists), a `raw_payloads` table holding the verbatim API responses, and `task_entities` linking every entity back to the tasks that
found it.

Each source has its own PostgreSQL schema (`spotify`, `discogs`, `bandcamp`), and the `catalog`
schema links the same artists, labels and releases across them. `ops.tasks` is the shared history:
one row per run of any source, and per catalog build.

Re-running a scrape is idempotent: parents are upserted and child collections are replaced, so
nothing duplicates and nothing is orphaned. Provenance is the exception — it accumulates, so a
later task never erases what an earlier one recorded:

Each link records *why* the task saw the entity — `target`, `member` or `discovered` — plus
`added_at` where the API provides it. "What is in my library" is "what a `saved_tracks` task linked
as a member".

```bash
uyecat task show <uuid>       # what this task produced
uyecat task resume <uuid>     # repeat an incomplete task under the same UUID
uyecat show artist Radiohead  # how many tasks have touched this artist
```

See [docs/data_model.md](docs/data_model.md) for the table list.

## Spotify API constraints

The live OpenAPI schema marks a lot as deprecated, which shapes the design: the batch endpoints and
several metadata fields are all flagged. They still answer for now, so `UYECAT_ALLOW_DEPRECATED`
defaults to `true` (over 10x fewer requests, about 4x faster); set it to `false` to stay strictly on
the non-deprecated endpoints — the stored result is the same either way. Details in
[docs/spotify_api.md](docs/spotify_api.md).

## Development

```bash
uv sync --all-extras
uv run task fmt        # ruff format .
uv run task lint       # ruff check .
uv run task typecheck  # mypy src/ tests/
uv run task test       # pytest (parallel, 80% coverage enforced)
uv run task audit      # pip-audit
uv run pre-commit install
```

Database tests start a throwaway Postgres container through
[testcontainers](https://testcontainers-python.readthedocs.io/), so Docker must be running. Point
`UYECAT_TEST_DB_URL` at an existing database to reuse one instead.

```bash
uv run --group docs mkdocs serve   # docs with live reload
uv run cz bump                     # version, CHANGELOG and tag
```

## Architecture

```
src/uyecat/
  cli/             Typer commands, Rich rendering, async bridge
  app/            Use cases, task lifecycle, queries, provenance decorator
  domain/          Entities, ports (Protocols), errors — no I/O, no frameworks
  infra/
    http/          Pacing and retries shared by the API clients
    spotify/       Auth (app + PKCE), client, pagination, schemas, gateways
    discogs/       Client, schemas, gateway
    bandcamp/      Client, fetcher, page parser
    db/            SQLAlchemy models, source-aware identity, repositories, unit of work
  core/            Settings and the composition root
  utils/           Console, logging, output formatting
migrations/        Alembic (async)
```

Dependencies point inwards: `domain` ← `app` ← `infra`/`cli`.

## License

MIT — see [LICENSE](LICENSE).
