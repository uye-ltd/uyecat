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
| `GET /me`, `/playlists/{id}` | live, user token | — |
| `GET /me/following`, `/me/tracks`, `/me/albums`, `/me/playlists` | live, user token | 50 |
| `GET /playlists/{id}/items` | live, user token | 50 |

`UYECAT_ALBUM_PAGE_SIZE` defaults to 50 because the API has historically accepted it. If a
request is refused with HTTP 400 the client logs a warning and retries that page at 10, then keeps
using 10 for the rest of the walk.

A listing is walked while the response has a `next` link, from the offset that link names: a page
can be short or empty with more pages after it. An empty page ends the walk only when `total` is
absent or the next offset has reached it, and a link that does not move forward ends it too.
Search is the exception, for artists and labels alike, see [below](#neither-total-nor-next-says-where-a-search-ends).

## Renamed playlist fields

Spotify's February 2026 changelog renamed `tracks` on a playlist object to `items`, and `track`
on a playlist entry to `item`. Responses observed during the transition carry both keys. The
scraper reads the new key and falls back to the old one when it is absent or `null`, and
`backfill` goes through the same schemas, so payloads stored before the rename still replay.

An entry whose `item` (or `track`) is `null` is a removed track: it is skipped and keeps its
position. An entry with **neither** key is treated as a format error and fails the read, because
skipping every entry would replace the stored playlist with an empty one. A playlist object with
neither `items` nor `tracks` (possible for other people's playlists) is stored with a total of 0.

## Deprecated endpoints

Marked `deprecated: true` in the schema and unavailable to apps created after 2024-11-27:

`GET /artists` · `GET /albums` · `GET /tracks` (the batch forms) · `/artists/{id}/top-tracks` ·
`/artists/{id}/related-artists` · `/audio-features` · `/audio-analysis` · `/recommendations` ·
`/markets` · `/browse/*`

Losing the batch endpoints is what makes a large scrape expensive: an artist with 200 releases of
about 12 tracks needs roughly 2600 requests instead of under 100, or about 200 instead of under 20
without the per-track read.

`UYECAT_ALLOW_DEPRECATED` defaults to **true**, so `GET /albums?ids=` (20 per call) and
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

`UYECAT_MARKET` (default `US`) is sent with every catalog request.

**It limits what is found.** The schema says that with a market only content available there is
returned, so a release licensed elsewhere but not in the US is left out of the artist's listing and
of a search. Nothing reports the omission: the run counts only the releases it was given and ends
as `succeeded`. If an artist or a label looks incomplete:

- repeat the scrape with another market (`scrape artist <ref> --market DE`). What it finds is added
  to what is stored, and nothing is removed;
- or send no filter: `--market ""` for one run, an empty `UYECAT_MARKET` for all. The schema
  promises nothing for that case with the app-only token (it calls the content "unavailable for the
  client"), so compare the counts.

With a user token (`library`) the country of the account takes priority over the setting.

When a market is supplied, Spotify returns `is_playable` and `restrictions` **instead of**
`available_markets`. The `album_markets` and `track_markets` tables therefore stay empty unless the
setting is cleared, in which case `available_markets` comes back (while `is_playable` does not).

## Authorization

`scrape`, `search` and `show` read public catalog data with the app-only **Client Credentials**
flow: no user authorization, no scopes, no refresh tokens, and the access token is held in memory.
`library` reads your own account and runs as the user (Authorization Code with PKCE); see
[Authorization](auth.md). Either token is renewed before it expires; an HTTP 401 forces one refresh,
shared by every request that token was refused to, and a single retry. A token request that fails in
passing is retried like any other.

The client secret is read from `UYECAT_CLIENT_SECRET` into a Pydantic `SecretStr`, so it
never appears in logs or reprs.

## Rate limits

Spotify measures a rolling 30-second window and publishes no fixed number; development-mode apps get
a much smaller allowance than apps with extended quota.

The client therefore combines a token bucket (`UYECAT_REQUESTS_PER_SECOND`, default 8) with
a concurrency semaphore (`UYECAT_CONCURRENCY`, default 5), and on failure:

| Response | Behaviour |
|----------|-----------|
| 429 with `Retry-After` under `UYECAT_MAX_RETRY_AFTER` | Sleep exactly that long, then retry |
| 429 with a longer `Retry-After` | Stop with a clear error — see below |
| 429 without the header | Exponential backoff with jitter |
| 5xx, timeouts, transport errors | Exponential backoff with jitter |
| 401 | One token refresh, shared by all refused requests, then retry |
| 403 / 410 on a batch endpoint | Disable batching for the run, fall back to singular reads |
| 404 | Skip the entity, log a warning, mark the run `partial` |
| Other 4xx | Raise with the `error.message` from the body |

Retries are capped by `UYECAT_MAX_RETRIES` (default 5).

An artist or label walk does not end at one album it cannot read. When a batch fails for any reason
but the quota or the login, its albums are read again one at a time. One that still fails, itself or
in its track reads, is stepped over whole: nothing of it is stored, the log names it, and
`albums_failed` counts it. The run ends `partial`; `task resume` and the next `library deepen` try
only what is missing. Five such albums in a row end the walk as `failed`, since the fault is then
hardly theirs. `library deepen` counts the row across artists.

### An exhausted quota is not a pause

When the app's rolling quota runs out, Spotify answers 429 with a `Retry-After` measured in
**hours** — 85014 seconds (23.6h) is a real value seen while sweeping a large playlist library.
Obeying that literally would leave the CLI asleep for a day, indistinguishable from a hang.

So anything above `UYECAT_MAX_RETRY_AFTER` (default 300s) stops the run instead:

```
rate limited until 01:40 UTC (in 23.6h); the app's quota looks exhausted. Re-run then —
committed work is kept. Raise UYECAT_MAX_RETRY_AFTER above 85014 to wait it out instead
```

Because writes are committed in batches, everything already fetched stays in the database. How to
continue depends on the command; see the getting-started guide. Raise the setting if you would
rather have it wait.

### The window is 24 hours, rolling, and per endpoint group

Measured twice against the same exhaustion:

| observed | `Retry-After` | points at |
|---|---|---|
| 2026-09-20 03:01:52 UTC | 81539 (22.6 h) | **2026-09-21 01:40:51 UTC** |
| 2026-09-21 00:53:40 UTC | 2831 (47 min) | **2026-09-21 01:40:51 UTC** |

The same instant to the second, so this is not a daily reset at a fixed hour: the allowance
frees up 24 hours after the burst that consumed it — a library sweep that began around
01:40 UTC the previous day.

It is also **not one pool**. At 00:53 UTC on the 21st, `/me/playlists` answered 429 while
`/search` and `/artists/{id}` served normally, which is why a `scrape label` run had gone
through untouched the evening before. Refusals are therefore filed per endpoint group (the
first path segment) and one blocked group says nothing about the others.

Nothing reports a remaining allowance, so the only evidence is a refusal. Each one is stored
in `rate_limits` — newest per group — and `library status` reads it back:

```
quota   me       blocked until 01:40 UTC (in 46m)
        search   clear
```

The use cases treat this as a **stop, not a failure**: the task is closed as `partial` with its
counters, and the CLI exits 0 with the reason printed. See "Stopping, resuming and budgets" in
the getting-started guide.

### Spending less

Spotify's own advice, in order of effect:

1. **Apply for extended quota mode** in the developer dashboard. It is the only thing that raises
   the ceiling; everything below only makes a run survive it.
2. **Use `snapshot_id`** so unchanged playlists are not re-read. `library playlists` does, via
   `playlists.items_snapshot_id`.
3. **Prefer batch endpoints** — `UYECAT_ALLOW_DEPRECATED=true` (the default) does, at
   over 10x fewer requests (see "What a deep walk actually costs").
4. **Do not re-fetch what a payload already carried.** A full album brings its first page of
   tracks and a track brings its album; both are stored rather than read again, and
   `uyecat backfill` recovers them from `raw_payloads` with no requests at all.


## Labels: no entity, no documented filter

There is no `/labels/{id}`, and the only trace of a label anywhere in the API is
`album.label` — free text, present **only** on a full album, absent from the simplified one
a search returns.

The OpenAPI schema lists the search filters as `album`, `artist`, `track`, `year`, `upc`,
`tag:hipster`, `tag:new`, `isrc` and `genre`. **`label` is not among them**, although
`q=label:"Warp"&type=album` does work today. Undocumented behaviour carries no promise, so
`scrape label` refuses to run unless `UYECAT_ALLOW_UNDOCUMENTED=true`. That is a
stricter default than `ALLOW_DEPRECATED`, deliberately: a deprecated endpoint is in the
schema and marked, this is not in it at all.

Three consequences shape the command:

| | |
|---|---|
| search `limit` is 10, `offset` ≤ 1000 | one query reaches at most 1000 hits |
| hits are simplified albums | they carry no `label`, so a hit is a *candidate* |
| the filter is loose | the candidate must be checked against the real field |

So every hit is fetched in full and kept or rejected on what the album itself says. A
rejected candidate is still stored — it was paid for and it is a real album — but linked to
the task as `discovered`, while confirmed ones are `member`. "The label's catalogue" is the
`member` set.

### Neither `total` nor `next` says where a search ends

Measured against a real label: `label:"Stroom"` reports `total: 10` on the first page with
`next: null`, then `total: 100` at offset 10, `200` at offset 100, and finally `233` — the
true count — only once paging reaches the end. `total` is a lower bound that grows as you
page, and `next` is null on a first page with 22 more pages behind it.

So the walk ignores both and pages until the **first empty page**, which is exact. Nothing
in the code may branch on a search `total`; the reason `SearchPage` carries no count is to
stop that from being tried.

The consequence for the 1000 cap is that it cannot be predicted, only hit. When the walk
reaches it, the report sets `truncated`, the task keeps it among its attempt counters (`task show`
prints them), and the command says to narrow the query with `--year` — which
is a documented filter. Splitting automatically would mean paging the first 1000 hits again
inside each half, for no new information. The status stays `succeeded`: resuming would hit the same
cap.

Label strings are messy — "Warp", "Warp Records", "WARP RECORDS LTD." — so comparison folds
case, punctuation and trailing corporate words (`normalize_label`). `--exact` turns that
off. The fold never drops a distinguishing word, so "Mute" does not match "Muted Vision".

**This is not a complete catalogue** and should not be read as one. For that, a label is a
proper entity with an MBID in MusicBrainz, whose `/ws/2/release?label=<mbid>` is documented
and uncapped — and the schema is already built for a second source.

## What a deep walk actually costs

Measured over three artists: **287 releases each**, 861 albums, at 4.15 req/s, which is what the
token bucket allows once latency is counted. The breakdown is the point:

| album_group | per artist | |
|---|---|---|
| `appears_on` | 216 | 75% — other people's records the artist features on |
| `album` | 37 | |
| `compilation` | 23 | |
| `single` | 19 | |

So `--include-groups album,single` removes three quarters of the work without touching the
artist's own catalogue, which is why `library deepen` takes that flag.

Each group is listed by a request of its own, because the listing need not say which group an
album is in and `album_type` cannot tell an appearance from the artist's own album. That costs at
most three requests more per artist. An album found in several groups keeps the first of `album`,
`single`, `compilation`, `appears_on`.

So one such artist costs, with batches on (`UYECAT_ALLOW_DEPRECATED`) and 50 albums to a page:

| | all four groups | `album,single` |
|---|---|---|
| the artist | 1 | 1 |
| listings, a page or more per group | 8 | 2 |
| albums, 20 at a time | 15 | 3 |
| with `--full-tracks`, about | +72 | +14 |

Without batches every album is a request, and with `--full-tracks` every track too. `library status`
and `library deepen --dry-run` do this sum with the average over the artists you have walked. An
album that several of them share is read once, which the sum leaves out. `scrape label --dry-run`
prices its candidates at the same rates.

### Tracks come with the album

A full album payload carries its first page of tracks, and **98.8% of albums have 50 or
fewer** — so that page is all of them. Those are the same `SimplifiedTrack` objects
`/albums/{id}/tracks` would serve, which makes the second request pure waste.
`AlbumFetcher` now takes the inline page whenever `tracks_total` says it is complete, and
pages only the 1.2% that are longer. If fewer tracks than `tracks_total` come back even so, the
difference is counted in `tracks_missing`: the run ends `partial`, and the album counts as stored.

Those inline tracks get no `raw_payloads` row of their own; the album's stored response
already contains them, and that is what `backfill` reads them back out of.

### The per-track read is the expensive half

`/tracks?ids=` adds exactly three fields over the simplified track — `album`,
`external_ids`, `popularity` — of which only **ISRC** matters, as the key for matching
against MusicBrainz later. The endpoint takes 50 ids, so the tracks of a whole batch of albums
are asked for together. At about 12 tracks an album it is still most of the cost:

| | requests per album |
|---|---|
| batched `/albums?ids=` (20 at a time) | 0.05 |
| batched `/tracks?ids=` (50 at a time) | 0.25 |

`library deepen` therefore leaves it **off** by default and `scrape artist` leaves it on:
one is a targeted request, the other is tens of thousands of artists. `--full-tracks`
turns it back on, whatever `UYECAT_FETCH_FULL_TRACKS` says.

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
