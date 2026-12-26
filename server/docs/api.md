# HTTP API

`uyecat serve` (`src/uyemanager/api/`) is what the web client talks to: jobs, scan settings, the
state of the sources, of the catalog build and of parsing stored responses again, the collection, the match review and statistics. It
runs no scans itself; the [worker](jobs.md#the-worker) does.

```bash
uv run uyecat serve            # http://127.0.0.1:8040, from server/, with the database of server/.env
docker compose -f compose.dev.yaml up --build    # from the root: a database of its own, hot reload
```

Routes are under `/api/v1`. `/live`, `/ready` and `/metrics` (Prometheus) need no login. Outside
production `/docs` shows every route with its models.

## Login

Every route under `/api/v1` needs a Keycloak access token (`Authorization: Bearer`) of the client
`uyecat`, with the audience `uyecat-api` and the role `editor`; on the server uye-gate adds it. Set
`UYECAT_KEYCLOAK_ISSUER` and `UYECAT_KEYCLOAK_INTERNAL_URL`.

For local development, `UYECAT_API_ENVIRONMENT=development` and `UYECAT_API_DEV_USER=demo` add
`/auth/login`, which signs that user in with a cookie and no password. The environment is
`production` unless set, and there the server refuses to start with a demo user.

The login of Spotify is another one, of the user of the sources: `GET /sources` says whether it is
there and what it lacks. `/spotify/login` shows it, starts one and ends it, and
`POST /spotify/callback` finishes it ([how](auth.md#logging-in-from-the-web-client)). Its failures are
problems with the code `spotify_login_<reason>`: `not_configured`, `denied`, `expired`,
`wrong_state`, `redirect_uri`, `rejected` (409) and `network` (503).

No route gives out a token, with one exception: `POST /spotify/player-token` gives the access token
and its expiry, because Spotify's Web Playback SDK plays in the browser and takes nothing else
([why and what it allows](auth.md#the-player)). Never the refresh token. Its failures are
`spotify_player_<reason>`: `not_configured`, `not_logged_in`, `scopes_missing`, `renewal_refused`
(409) and `unreachable` (503).

## Errors

Every error is an [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) problem
(`application/problem+json`) with `code` and `request_id`, which the log has too. `api/errors.py`
maps the errors.

| Status | `code` | Meaning |
| --- | --- | --- |
| 401, 403 | `login_required`, `editor_required`, `cross_site` | Who is calling |
| 404 | `not_found` | |
| 409 | `conflict` | The job is not in a state that allows this |
| 409 | `source_not_authorized` | A source has no login or token; `type` tells it apart |
| 422 | `invalid` | The request; `errors` names the fields |
| 503 | `source_quota` | A source refuses requests until `retry_at` |
| 503 | `source_unavailable`, `database_unavailable`, `identity_unavailable` | Try again later |

A failed step keeps the raw text of its error in `error`, and `error_kind` says what it was
(`unreachable`, `source_error`, `quota`, `login`, `not_found`, ...) so that a client can put it in its
own words; events and `attention` carry the same.

A preview asks several sources, so it answers 200 and says of each one why it could not, in
`problem.kind`: `login`, `quota` (with `retry_at`), `disabled` (this server does not do it) or `error`. A candidate comes with what tells namesakes
apart, where the source says it: a picture, followers, genres. None of it is stored with the job.

## The collection

| Routes | What they give |
| --- | --- |
| `/artists`, `/labels` | Lists with search, filters and order; `/{id}` says what each source has given and what a job can still load |
| `/artists/{id}/collaborators`, `/labels/{id}/artists` | Who is credited together, who releases on a label |
| `/releases` | Albums as works, also of one artist or label; `/{id}` gives editions, tracks, credits and why the records are one |
| `/tracks` | Recordings of Spotify and Bandcamp; `/{id}` the releases that list one |
| `/search` | The best matches of every kind for one search field |
| `/library/...` | Followed artists, saved albums and tracks, playlists of the Spotify library; with `past=true`, what was there earlier |
| `/records`, `/records/entry` | The stored responses of a source record; the entry it belongs to now |
| `/matches`, `/matches/decisions` | Suggested matches and the decisions made |
| `/curation`, `/curation/{kind}/{id}`, `.../tags` | [Your tags, notes, favourites and hidden entries](data_model.md#your-own-data-schema-curation); lists take `tag`, `favourite`, `hidden` and their items carry `marks` |
| `/matches/side` | What the catalog knows of one side of a suggestion |
| `/statistics` | Artists, labels, releases and tracks listed, and those first seen lately; size of the database, rows and records; the last build |

Reads see one state of the database and wait for nobody, a catalog build included. Before the first
build the catalog is empty; the library is read from what the scans stored.

**The library** is what is in it now, as far as the scans say: what the latest scan that read the
whole listing saw ([how that is told](data_model.md#what-is-in-the-library-now)). That is what
`/library`, `library=followed|saved`, `saved=`, the counts and the relation of an entry mean. What an
earlier scan saw and is gone stays reachable: `past=true` on the library lists, `library=former` on
artists and labels, `saved_before=true` on releases, and the `former_*` and `*_before` counts.

**Pages.** A list takes `limit` (at most 200) and `cursor`, the `next_cursor` of the page before; a
null one ends the list. A cursor serves the list and order it came from, anything else is 422. Rows
added while paging make no row appear twice or go missing. Lists give no total, except the number of
suggestions.

**What a client may keep.** Ids of entries survive a rebuild while their records stay together. A
merge or a split retires some (404), and `db reset` starts them again. A source key (`source:key`)
lasts: keep that, and ask `/records/entry` for the id it has now.

**Decisions** name two source keys and take effect with the next build: the answer carries the state
of the build.

**Discogs data.** Whatever carries a name lists its `sources`, and with Discogs among them
`discogs_fetched_at`: show the date with it ([why](catalog.md#discogs-data)). Tracks have no Discogs
data. Stored responses are bounded in size, and of a Bandcamp page only what it shows is given.

## The catalog

`GET` and `POST /catalog/build` show the build and ask for one. `/catalog/reparse` does the same for
[parsing the stored responses again](jobs.md#parsing-stored-responses-again): the worker does it, never
a request of the API.

## Notifications

`GET /notifications` says whether [messages to Telegram](jobs.md#messages-to-the-user) are configured,
how many wait and what failed last. `POST /notifications/test` puts a test message into the outbox
for the worker to send; 409 without a configured service.

## Polling

Poll `GET /api/v1/overview`: the head of the queue with progress, the sources, the catalog build and
what needs the user. It says when to ask again in `poll_after_seconds`: 2 while something runs, else
30. It takes a handful of queries; whether the catalog is due is looked up at most every 30 seconds.

`GET /api/v1/jobs/{job_id}/events?after=<last id>` returns what is new of one job.

Times are in UTC. No total limit of Spotify is given anywhere: Spotify does not tell it. What is known
is the requests of the last 24 hours, the ceiling the user has set for large jobs, and until when a
refusal lasts.

## Schema

The client is generated from `client/openapi/openapi.json`. After changing a route or a wire model:

```bash
uv run poe openapi
```

A test fails while the committed file is out of date. Operation ids are `<tag>-<function name>`:
renaming either renames what the client calls.

## Migrations

With `UYECAT_DB_MIGRATION_URL` set, to a role that owns the schema, the server applies pending
migrations before it serves; several servers wait for each other. Without it, it changes no schema:
run `uyecat db upgrade`.
