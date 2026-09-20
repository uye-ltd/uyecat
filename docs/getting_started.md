# Getting Started

## Requirements

- Python 3.13+
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Docker (for PostgreSQL and for the database tests)

## Installation

```bash
git clone https://github.com/rwrotson/spotify-scraper
cd spotify-scraper
uv sync --all-extras
uv run pre-commit install
```

## Spotify credentials

1. Open the [Developer Dashboard](https://developer.spotify.com/dashboard) → **Create app**.
2. Redirect URI: `http://127.0.0.1:8888/callback`. The Client Credentials flow never redirects, but
   the dashboard requires one. `localhost` and wildcards are rejected by Spotify.
3. Select **Web API**.
4. Copy the Client ID and secret into `.env`:

```bash
cp .env.example .env
```

```dotenv
SPOTIFY_SCRAPER_CLIENT_ID=...
SPOTIFY_SCRAPER_CLIENT_SECRET=...
```

Scraping the public catalog needs nothing more. Reading **your own library** needs a separate,
one-time browser login — see [Authorization](auth.md):

```bash
uv run spotify-scraper auth login --scope user-follow-read --scope user-library-read
```

## Running everything in containers

```bash
docker compose run --rm app scrape artist 4Z8W4fKeB5YxbusRsdQVPb
```

Compose starts PostgreSQL, waits for its health check, runs `alembic upgrade head` through the
one-shot `migrate` service, and only then runs the command.

## Running the CLI locally

```bash
docker compose up -d postgres
uv run spotify-scraper db upgrade
uv run spotify-scraper scrape artist "Radiohead"
```

## Global flags

These work in front of any subcommand:

```bash
uv run spotify-scraper --verbose scrape artist <id>          # DEBUG logging
uv run spotify-scraper --output-format json show stats       # machine-readable output
uv run spotify-scraper --version
uv run spotify-scraper --authors
```

## A first scrape

```bash
# See what the artist reference resolves to, and how many releases are involved.
uv run spotify-scraper scrape artist "Radiohead" --dry-run

# Albums and singles only, no per-track fetch — much faster.
uv run spotify-scraper scrape artist "Radiohead" \
    --include-groups album,single --no-full-tracks

# Everything, including appearances on other artists' releases.
uv run spotify-scraper scrape artist "Radiohead"
```

A large artist can take a long time: without the deprecated batch endpoints each release and each
track is a separate request. `--dry-run` tells you the release count before you commit to it.

## Your own library

Each source is its own command and its own task; they are never mixed.

```bash
uv run spotify-scraper library followed        # artists you follow
uv run spotify-scraper library saved-tracks    # Liked Songs, with albums and artists
uv run spotify-scraper library saved-albums
uv run spotify-scraper library playlists --owned-only
uv run spotify-scraper library playlist https://open.spotify.com/playlist/<id>
```

These are cheap — the library endpoints return complete objects, so a few thousand liked songs is
a handful of requests, and a saved album brings its tracks with it.

Playlists are the exception, because their contents are paged. A playlist whose `snapshot_id` is
unchanged since its items were stored is skipped entirely, so the second run of an unchanged
library costs two requests instead of hundreds:

```bash
uv run spotify-scraper library playlists
uv run spotify-scraper library playlists --force          # re-read them anyway
uv run spotify-scraper library playlists --max-playlists 20
```

## Stopping, resuming and budgets

A sweep too big for one sitting does not have to finish. Ctrl-C, an exhausted quota, or a spent
`--max-playlists` / `--max-artists` / `--max-requests` all end the run **between** items: the
task is closed as `partial` with its counters, never left saying `running`, and every item it
reached is committed.

**Resuming is re-running the same command.** There is no cursor and no run to point at: what is
already stored is skipped, so each run takes the next slice.

```bash
uv run spotify-scraper library status         # what is stored, what is owed
uv run spotify-scraper library playlists      # picks up where the last run stopped
```

## Going deep on the artists

Walking each artist's full catalog is `library deepen`, and it is its own command because it is
the slow half — tens of thousands of requests for a large library, against a rate limit measured
in a rolling 30-second window. Splitting it from the sweep means a day's slice never pays for the
sweep again.

```bash
uv run spotify-scraper library deepen --dry-run                     # how many, roughly how costly
uv run spotify-scraper library deepen --from saved-albums --max-requests 2000
uv run spotify-scraper library deepen --from saved-albums           # tomorrow: the next slice
```

- `--from followed|saved-tracks|saved-albums|playlists|artists|all` — where the artists were seen.
  Repeatable. The selection is a query over provenance, so it works days after the sweep.
- `--artists primary|all` — `primary` is the act a release is credited to; `all` adds features and
  album collaborators. An artist a task enumerated in its own right, such as one you follow,
  counts either way.
- `--stale-after DAYS` (default 30) — artists fetched more recently are skipped, which is what
  makes repeated runs add up. `0` refreshes everyone.

Each artist becomes an `artist_catalog` child task of the deepen task.

## Inspecting the result

```bash
uv run spotify-scraper show stats                # row counts and recent tasks
uv run spotify-scraper show task <task-id>       # what one task produced
uv run spotify-scraper show artist "Radiohead"   # releases, plus the tasks that found the artist
uv run spotify-scraper --output-format json show artist "Radiohead" | jq '.releases | length'
```

Straight SQL works too:

```bash
docker compose exec postgres psql -U spotify -d spotify -c \
  "select name, release_date, total_tracks from albums order by release_date desc limit 10;"
```

## Backfilling

Everything the API returned is kept verbatim in `raw_payloads`, so when a mapper improves you can
apply it to what you already have instead of scraping again:

```bash
uv run spotify-scraper backfill --dry-run
uv run spotify-scraper backfill
```

It makes no API calls, so it also works when Spotify's daily quota is spent.

## Idempotence and provenance

Scrapes are idempotent — re-running the same command updates rows in place instead of duplicating
them, and an interrupted run keeps the releases it already committed. `show stats` lists recent
tasks with their status (`succeeded`, `partial`, `failed`) and counters.

Each run is a new task, and every entity it writes is linked to it. Those links accumulate, so an
artist picked up by several tasks remembers all of them:

```bash
uv run spotify-scraper --output-format json show artist "Radiohead" | jq '.tasks | length'
```

## Schema management

```bash
uv run spotify-scraper db current
uv run spotify-scraper db upgrade
uv run spotify-scraper db downgrade -- -1     # `--` is needed for relative revisions
uv run spotify-scraper db reset --yes         # drops every table, then re-applies
```

New migrations are generated with Alembic directly:

```bash
uv run task makemigration "describe the change"
```

## Shell completion

```bash
uv run spotify-scraper completion install
uv run spotify-scraper completion show
```
