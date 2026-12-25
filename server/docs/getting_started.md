# Getting Started

## Requirements

- Python 3.14+ (uv installs it)
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Docker (for PostgreSQL and for the database tests)

## Installation

```bash
git clone https://github.com/uye-ltd/uyecat
cd uyecat/server
uv sync --all-groups
```

Every `uv` and `uyecat` command in these guides runs from `server/`: the CLI reads the `.env` of the
directory it is started in.

## Spotify credentials

1. Open the [Developer Dashboard](https://developer.spotify.com/dashboard) → **Create app**.
2. Redirect URI: `http://127.0.0.1:8888/callback`. The Client Credentials flow never redirects, but
   the dashboard requires one. `localhost` and wildcards are rejected by Spotify.
3. Select **Web API**.
4. Copy the Client ID and secret into `server/.env`:

```bash
cp .env.example .env
```

```dotenv
UYECAT_CLIENT_ID=...
UYECAT_CLIENT_SECRET=...
```

Scraping the public catalog needs nothing more. Reading **your own library** needs a separate,
one-time browser login — see [Authorization](auth.md):

```bash
uv run uyecat auth login --scope user-follow-read --scope user-library-read
```

## Discogs token

The `discogs` commands need a personal access token from
[discogs.com/settings/developers](https://www.discogs.com/settings/developers), since Discogs refuses
anonymous requests. Spotify credentials are not needed for them.

```dotenv
UYECAT_DISCOGS_TOKEN=...
```

## Running everything in containers

Compose commands run from the repository root:

```bash
docker compose run --rm app scrape artist 4Z8W4fKeB5YxbusRsdQVPb
```

Compose starts PostgreSQL, waits for its health check, runs `alembic upgrade head` through the
one-shot `migrate` service, and only then runs the command.

Compose uses two env files. The `app` and `migrate` containers get their settings from
`server/.env`. The `${...}` in `compose.yaml`, which configure the `postgres` service (its role,
password, database, address and port), are filled from the `.env` in the repository root. If you
change `UYECAT_DB_USER`, `UYECAT_DB_PASSWORD`, `UYECAT_DB_NAME`, `UYECAT_DB_PORT` or
`UYECAT_DB_BIND`, put the same value into both. Do not run bare `docker compose` from `server/`:
it would fill them from `server/.env`. See [local development](../../docs/agents/local-dev.md).

Postgres is published on `127.0.0.1` only, since it holds your OAuth tokens and the default password
is well known. `UYECAT_DB_BIND` publishes it on another address. Inside the containers
`UYECAT_DB_URL` is ignored: they always use the `postgres` service.

## Running the CLI locally

```bash
uv run poe up                  # docker compose up -d postgres
uv run uyecat db upgrade
uv run uyecat scrape artist "Radiohead"
```

## Global flags

These work in front of any subcommand:

```bash
uv run uyecat --verbose scrape artist <id>          # DEBUG logging
uv run uyecat --output-format json show stats       # machine-readable output
uv run uyecat --version
uv run uyecat --authors
```

Errors, warnings and the progress bar go to stderr, so stdout holds only the result.

## A first scrape

```bash
# See what the artist reference resolves to, and how many releases are involved.
uv run uyecat scrape artist "Radiohead" --dry-run

# Albums and singles only, no per-track fetch — much faster.
uv run uyecat scrape artist "Radiohead" \
    --include-groups album,single --no-full-tracks

# Everything, including appearances on other artists' releases.
uv run uyecat scrape artist "Radiohead"
```

A large artist can take a long time: without the deprecated batch endpoints each release and each
track is a separate request. `--dry-run` tells you the release count before you commit to it.

## Your own library

Each source is its own command and its own task; they are never mixed.

```bash
uv run uyecat library followed        # artists you follow
uv run uyecat library saved-tracks    # Liked Songs, with albums and artists
uv run uyecat library saved-albums
uv run uyecat library playlists --owned-only
uv run uyecat library playlist https://open.spotify.com/playlist/<id>
```

These are cheap — the library endpoints return complete objects, so a few thousand liked songs is
a handful of requests, and a saved album brings its tracks with it.

Playlists are the exception, because their contents are paged. A playlist whose `snapshot_id` is
unchanged since its items were stored is skipped entirely, so the second run of an unchanged
library costs two requests instead of hundreds:

```bash
uv run uyecat library playlists
uv run uyecat library playlists --force          # re-read them anyway
uv run uyecat library playlists --max-playlists 20
```

A playlist whose tracks cannot be read (refused, or gone) is stepped over and counted in
`playlists_failed`; the run ends `partial`, its stored tracks stay as they were, and the next run
tries it again. Neither these nor unchanged playlists count towards `--max-playlists`, so repeating
the command always moves on. Five other failures in a row (not refusals of one playlist) end the run
as `failed`, since that usually means the network or the login.

## Stopping, resuming and budgets

A sweep too big for one sitting does not have to finish. Ctrl-C, an exhausted quota, or a spent
`--max-playlists` / `--max-artists` / `--max-requests` all end the run **between** items: the
task is closed as `partial` with its counters, never left saying `running`, and every item it
reached is committed.

How to go on depends on the command, and its output says so:

- `library playlists` and `library deepen`: **re-run the same command**. What is already stored is
  skipped, so each run takes the next slice. With `library playlists --force` and
  `library deepen --stale-after 0` a new run starts over, so continue those with
  `task resume <task-id>`: it skips the playlists or artists read since the task began.
- `scrape artist` and `scrape label`: `task resume <task-id>`. Albums stored since the task began
  are skipped and counted in `albums_skipped`. Running the command again fetches everything anew.
- `library followed`, `saved-tracks` and `saved-albums` are read from the start every time. They
  cost a handful of requests.

A budget never cuts a run so short that it gets nowhere: a walk stores at least one batch of
albums, and `library playlists` reads at least one playlist, even when finding them has used the
budget up.

```bash
uv run uyecat library status         # what is stored, what is owed, what is blocked
uv run uyecat library playlists      # picks up where the last run stopped
```

When the allowance runs out, the message says the moment it lifts rather than a duration,
and `library status` remembers it afterwards — per endpoint group, because they are refused
separately:

```
quota   me       blocked until 01:40 UTC (in 46m)
        search   clear
```

So a blocked `library playlists` does not stop you scraping a label or running `deepen`;
those go through different endpoints. There is no way to ask Spotify how much allowance is
left, so a group only appears here once it has actually refused something.

## Going deep on the artists

Walking each artist's full catalog is `library deepen`, and it is its own command because it is
the slow half — tens of thousands of requests for a large library, against a rate limit measured
in a rolling 30-second window. Splitting it from the sweep means a day's slice never pays for the
sweep again.

```bash
uv run uyecat library deepen --dry-run                     # how many, roughly how costly
uv run uyecat library deepen --from saved-albums --max-requests 2000
uv run uyecat library deepen --from saved-albums           # tomorrow: the next slice
```

- `--from followed|saved-tracks|saved-albums|playlists|artists|all` — where the artists were seen.
  Repeatable. The selection is a query over provenance, so it works days after the sweep.
  `artists` are the ones you ran `scrape artist` for, with those on their releases.
- `--artists primary|all` — `primary` is the act a release is credited to; `all` adds features and
  album collaborators. An artist a task enumerated in its own right, such as one you follow,
  counts either way.
- `--stale-after DAYS` (default 30) — artists fetched more recently are skipped, which is what
  makes repeated runs add up. `0` refreshes everyone; continue such a run with `task resume`.
- `--include-groups album,single` — worth passing. An average artist's 287 releases are 75%
  `appears_on`: other people's compilations they feature on, not their catalogue.
- `--full-tracks` — off by default here, unlike `scrape artist`. It buys ISRC (the key for
  matching against MusicBrainz) at roughly five times the cost of everything else in an
  album, which at this scale is weeks of quota.

`library status` and `--dry-run` size the job from the artists already walked rather than a guess, in
the release groups you ask for, so they print a dash until one of those has been walked.

An artist that fails is counted in `failed` and tried again by the next run. It does not count
towards `--max-artists`, and neither does one that has nothing left but albums that cannot be read,
so repeating the command always moves on.

Each artist becomes an `artist_catalog` child task of the deepen task. What only such child tasks
saw is stored but never owed, so the depth stays the same and repeated runs come to an end. To go
deeper from one of those artists, run `scrape artist` for it.

## Inspecting the result

```bash
uv run uyecat show stats                # row counts and recent tasks
uv run uyecat task list                  # task history; filter with --source, --status, --kind or --target
uv run uyecat task show <task-id>        # what one task produced
uv run uyecat task resume <task-id>      # continue partial or failed work
uv run uyecat show artist "Radiohead"   # releases, plus the tasks that found the artist
uv run uyecat --output-format json show artist "Radiohead" | jq '.releases | length'
```

`task resume` retains the task UUID and its already-recorded provenance; its counters accumulate
across attempts. A task still marked `running` needs `--force`, which is only appropriate after
confirming the original process has stopped. Discogs and Bandcamp tasks resume the same way, without
Spotify credentials.

Straight SQL works too:

```bash
docker compose exec postgres psql -U spotify -d spotify -c \
  "select name, release_date, total_tracks from spotify.albums order by release_date desc limit 10;"
```

## Scraping a label

```bash
export UYECAT_ALLOW_UNDOCUMENTED=true
uv run uyecat scrape label "Stroom" --dry-run     # how many, roughly how costly
uv run uyecat scrape label "Stroom"
uv run uyecat scrape label "Warp" --exact --year 1990-1999
```

Spotify has no label entity, so this searches for candidates and then confirms each one
against the album's own `label`. It needs the opt-in above because the search filter it uses
is absent from the OpenAPI schema. Confirmed albums are linked to the task as `member`,
rejected candidates as `discovered` — both are stored:

```bash
uv run uyecat --output-format json task show <task-id> | jq .entity_counts
```

`--dry-run` pages the search to its end to count candidates exactly — Spotify's reported
`total` is a lower bound that grows as you page, so there is no cheaper honest count. If a
label has more hits than search will page through, the report says `truncated`; narrow it
with `--year 1990-1999` and run the spans separately.

Read [the Spotify API notes](spotify_api.md) before relying on the results: the search cap, the loose filter
and the messy label strings all mean this is what Spotify returns and confirms, not a
guaranteed complete catalogue.

## Backfilling

Everything the API returned is kept verbatim in `raw_payloads`, so when a mapper improves you can
apply it to what you already have instead of scraping again:

```bash
uv run uyecat backfill --dry-run
uv run uyecat backfill
uv run uyecat backfill --source discogs    # no token needed
uv run uyecat backfill --source bandcamp   # the default is spotify
```

It makes no API calls, so it also works when Spotify's daily quota is spent. Ctrl-C stops it after the
page in hand; what it has replayed stays, and a new run starts from the beginning.

After runs with `UYECAT_STORE_RAW_PAYLOADS=false` do not backfill Spotify: the saved responses are
older than the rows, and their values would come back. See
[the data model](data_model.md#backfilling-from-stored-payloads).

## Idempotence and provenance

Scrapes are idempotent — re-running the same command updates rows in place instead of duplicating
them, and an interrupted run keeps the releases it already committed. `show stats` lists recent
tasks with their status (`succeeded`, `partial`, `failed`) and counters.

Each run is a new task, and every entity it writes is linked to it. Those links accumulate, so an
artist picked up by several tasks remembers all of them:

```bash
uv run uyecat --output-format json show artist "Radiohead" | jq '.tasks | length'
```

## Linking the sources

Once more than one source is collected:

```bash
uv run uyecat catalog build      # offline
uv run uyecat catalog review     # suggestions, with the commands to decide on them
uv run uyecat catalog build      # applies the decisions
```

See [Catalog](catalog.md).

## Schema management

```bash
uv run uyecat db current
uv run uyecat db upgrade
uv run uyecat db downgrade -- -1     # `--` is needed for relative revisions
uv run uyecat db reset --yes         # drops every table, then re-applies
```

After the upgrade to `ab1200000018` run `uv run uyecat backfill` once: it finds, in the saved
responses, the albums that lost a track to another one. See
[the data model](data_model.md#a-track-can-be-on-several-albums).

`db reset` deletes everything collected from Spotify, Discogs and Bandcamp, and the catalog. Only
your login, your match decisions and your scan settings are [carried across](data_model.md#what-db-reset-keeps).

New migrations are generated with Alembic directly:

```bash
uv run poe makemigration "describe the change"
```

## Shell completion

```bash
uv run uyecat completion install
uv run uyecat completion show
```
