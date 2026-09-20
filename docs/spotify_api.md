# Spotify API notes

Everything below comes from the live OpenAPI schema at
<https://developer.spotify.com/reference/web-api/open-api-schema.yaml>. It is the reason the
scraper looks the way it does.

## Endpoints this scraper uses

| Endpoint | Status | Page size |
|----------|--------|-----------|
| `GET /artists/{id}` | live | — |
| `GET /artists/{id}/albums` | live | spec caps at **10** |
| `GET /albums/{id}` | live | — |
| `GET /albums/{id}/tracks` | live | 50 |
| `GET /tracks/{id}` | live | — |
| `GET /search` | live | spec caps at **10** |

`SPOTIFY_SCRAPER_ALBUM_PAGE_SIZE` defaults to 50 because the API has historically accepted it. If a
request is refused with HTTP 400 the client logs a warning and retries that page at 10, then keeps
using 10 for the rest of the walk.

## Deprecated endpoints

Marked `deprecated: true` in the schema and unavailable to apps created after 2024-11-27:

`GET /artists` · `GET /albums` · `GET /tracks` (the batch forms) · `/artists/{id}/top-tracks` ·
`/artists/{id}/related-artists` · `/audio-features` · `/audio-analysis` · `/recommendations` ·
`/markets` · `/browse/*`

Losing the batch endpoints is what makes a large scrape expensive: an artist with 200 releases needs
roughly 2500 single requests instead of about 150.

`SPOTIFY_SCRAPER_ALLOW_DEPRECATED` defaults to **true**, so `GET /albums?ids=` (20 per call) and
`GET /tracks?ids=` (50 per call) are used anyway: they still answer, and a full Radiohead scrape
drops from ~86s to ~19s. On the first HTTP 403 or 410 the gateway logs a warning, disables batching
for the remainder of the run, and falls back to the singular endpoints.

Set it to `false` to stay strictly on the non-deprecated endpoints. Nothing is lost either way —
the rows that land in Postgres are identical; only the request count and the wall clock change.

## Deprecated fields

These are still present in the response schema but may be omitted or empty:

- artist: `genres`, `popularity`, `followers`
- album: `label`, `popularity`, `genres` (always empty), `available_markets`
- track: `popularity`, `preview_url`, `available_markets`, `linked_from`

They are all nullable in the Pydantic schemas and nullable in the database. When Spotify returns
them they are stored; when it does not, the columns stay `NULL`.

## Market handling

`SPOTIFY_SCRAPER_MARKET` (default `US`) is sent with every catalog request.

When a market is supplied, Spotify returns `is_playable` and `restrictions` **instead of**
`available_markets`. The `album_markets` and `track_markets` tables therefore stay empty unless the
setting is cleared, in which case `available_markets` comes back (while `is_playable` does not).

## Authorization

Only public catalog data is read, so the app-only **Client Credentials** flow is used — no user
authorization, no scopes, no refresh tokens. The access token is held in memory and renewed 30
seconds before it expires; an HTTP 401 forces one refresh and a single retry.

The client secret is read from `SPOTIFY_SCRAPER_CLIENT_SECRET` into a Pydantic `SecretStr`, so it
never appears in logs or reprs.

## Rate limits

Spotify measures a rolling 30-second window and publishes no fixed number; development-mode apps get
a much smaller allowance than apps with extended quota.

The client therefore combines a token bucket (`SPOTIFY_SCRAPER_REQUESTS_PER_SECOND`, default 8) with
a concurrency semaphore (`SPOTIFY_SCRAPER_CONCURRENCY`, default 5), and on failure:

| Response | Behaviour |
|----------|-----------|
| 429 with `Retry-After` under `SPOTIFY_SCRAPER_MAX_RETRY_AFTER` | Sleep exactly that long, then retry |
| 429 with a longer `Retry-After` | Stop with a clear error — see below |
| 429 without the header | Exponential backoff with jitter |
| 5xx, timeouts, transport errors | Exponential backoff with jitter |
| 401 | One forced token refresh, then retry |
| 403 / 410 on a batch endpoint | Disable batching for the run, fall back to singular reads |
| 404 | Skip the entity, log a warning, mark the run `partial` |
| Other 4xx | Raise with the `error.message` from the body |

Retries are capped by `SPOTIFY_SCRAPER_MAX_RETRIES` (default 5).

### An exhausted quota is not a pause

When the app's rolling quota runs out, Spotify answers 429 with a `Retry-After` measured in
**hours** — 85014 seconds (23.6h) is a real value seen while sweeping a large playlist library.
Obeying that literally would leave the CLI asleep for a day, indistinguishable from a hang.

So anything above `SPOTIFY_SCRAPER_MAX_RETRY_AFTER` (default 300s) stops the run instead:

```
rate limited for 23.6h; the app's quota looks exhausted. Re-run later — committed work
is kept. Raise SPOTIFY_SCRAPER_MAX_RETRY_AFTER above 85014 to wait it out instead
```

Because writes are committed in batches, everything already fetched stays in the database and a
later re-run continues from there. Raise the setting if you would rather have it wait.

The use cases treat this as a **stop, not a failure**: the task is closed as `partial` with its
counters, and the CLI exits 0 with the reason printed. See "Stopping, resuming and budgets" in
the getting-started guide.

### Spending less

Spotify's own advice, in order of effect:

1. **Apply for extended quota mode** in the developer dashboard. It is the only thing that raises
   the ceiling; everything below only makes a run survive it.
2. **Use `snapshot_id`** so unchanged playlists are not re-read. `library playlists` does, via
   `playlists.items_snapshot_id`.
3. **Prefer batch endpoints** — `SPOTIFY_SCRAPER_ALLOW_DEPRECATED=true` (the default) does, at
   roughly 4x fewer requests end to end.
4. **Do not re-fetch what a payload already carried.** A full album brings its first page of
   tracks and a track brings its album; both are stored rather than read again, and
   `spotify-scraper backfill` recovers them from `raw_payloads` with no requests at all.


## Nullable everything

The schema calls many fields non-nullable and then sends `null` anyway. Two cases show up
constantly in a real library:

- **Empty collections as `null`** — `images` on a playlist with no cover, `genres` on an artist.
- **Fields of withdrawn content as `null`** — a track pulled from the catalog keeps its slot in a
  playlist but loses its `name`, and its album loses even its `id`.

`SpotifySchema` handles the first two shapes in one place: an explicit `null` on a field that has a
default reads as "not provided", so `images` becomes `()` and `name` becomes `""`. Fields the
schema already declares optional keep their `None`.

A missing **id** cannot be defaulted, so those entities are dropped instead: `to_artist`,
`to_album`, `to_track` and `to_playlist` return `None`, and the gateways skip them. A playlist's
`position` still counts the skipped slot, so stored positions match what you see in the app.

## Duplicates in cursor pages

`/me/following` can hand back the same artist on two consecutive cursor pages. Parent rows are
therefore deduplicated by key before writing — Postgres refuses to update a row twice in one
`ON CONFLICT` statement — and the cursor walk stops if `cursors.after` ever fails to advance.
