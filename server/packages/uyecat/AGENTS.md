# AGENTS.md

The `uyecat` library: it reads and parses Spotify, Discogs and Bandcamp. The application that
stores what it returns is [uyemanager](../../AGENTS.md); read that guide too for a change that
touches both.

## Boundary

- It never imports `uyemanager`, SQLAlchemy, asyncpg, Alembic, Typer or Rich. It knows nothing of
  what is stored: it asks through the ports, and the application implements them.
- A module both sides need lives here.
- `uv run poe lint-imports` enforces the contracts, and `uv run poe test-lib` runs these tests in an
  environment without SQLAlchemy. Run both from `server/`, as every other command.

## Architecture

Dependencies point inwards: `domain` ← `settings` ← `app` ← `infra`, as the import contract orders
the layers. `domain` imports nothing from the rest of the project. All internal imports are
**absolute**, using the `uyecat.` prefix.

```
src/uyecat/
  settings.py                    ApiSettings, DiscogsSettings, BandcampSettings (UYECAT_*)
  app/
    albums.py                    AlbumFetcher — album ids to stored albums and tracks
    scrape_artist.py             ScrapeArtistUseCase — orchestration only
    scrape_label.py              ScrapeLabelUseCase — search candidates, confirm, store
    scrape_discogs.py            ScrapeDiscogsUseCase — listing, masters' editions, releases
    scrape_bandcamp.py           ScrapeBandcampUseCase — account, listing, releases via the ports
    bandcamp_search.py           Pure choices over search hits: which account, which releases
    scan_library.py              ScanLibraryUseCase — one source per task, snapshot-gated
    quota.py                     Files an exhausted quota under its endpoint group
    tasks.py                     Shared task lifecycle
    task_requests.py             Reads a stored task back into the request that continues it
    stop.py                      StopController/RunLimits — cooperative stopping and budgets
    estimates.py                 What requests buy, for pricing a run
    source_links.py              The links a Discogs or Bandcamp task records
    dto.py, progress.py          ScrapeRequest/ScrapeReport; NullProgressReporter
  domain/
    models.py                    Frozen slotted dataclasses and StrEnums
    ports.py                     Narrow repository, gateway, decoder, and progress protocols
    harvest.py, labels.py        Derived payload data and pure label normalization
    normalization.py             Comparison keys for names
    discogs.py, discogs_ports.py Discogs entities and repository/unit-of-work protocols
    bandcamp.py, bandcamp_ports.py Bandcamp entities; BandcampFetcher/BandcampParser contracts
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
tests/uyecat_tests/              see server/AGENTS.md, "Tests"
```

Before touching `infra/spotify/user_auth.py`, `pkce.py` or `callback.py`, see
[Authorization](../../docs/auth.md). Before touching `infra/bandcamp/` or `app/scrape_bandcamp.py`,
see [Bandcamp](../../docs/bandcamp.md).

## Spotify API constraints

The live OpenAPI schema marks the batch endpoints (`GET /artists`, `/albums`, `/tracks`),
`/artists/{id}/top-tracks`, `/related-artists`, `/audio-features`, `/audio-analysis`,
`/recommendations`, `/markets` and `/browse/*` as deprecated, plus many individual fields
(`artist.genres`, `artist.popularity`, `artist.followers`, `album.label`, `track.popularity`,
`track.preview_url`, `*.available_markets`). They still answer for this app, so
`UYECAT_ALLOW_DEPRECATED` defaults to `true` (batch forms: over 10x fewer requests, ~4x faster) with
automatic fallback to the singular endpoints on the first 403/410. Set it to `false` for strict
mode; the stored result is identical. Deprecated *fields* are always stored when present. See
[the Spotify API notes](../../docs/spotify_api.md) before touching `infra/spotify/`.

All HTTP goes through `SpotifyHttpClient`. It shares `RetryingHttpClient` (`infra/http/client.py`)
with Discogs: the token bucket, the concurrency limit and retries (429 `Retry-After`, 5xx backoff,
one 401 refresh) live there, authorization and the error classes in the subclass.

## Labels and albums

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
spellings without dropping distinguishing words. See [the Spotify API notes](../../docs/spotify_api.md).

`AlbumFetcher` takes an album's tracks from the album payload itself when `tracks_total`
says the inline page is complete (98.8% of albums), and pages `/albums/{id}/tracks` only for
the rest — the two sources return the same `SimplifiedTrack`, so the request bought nothing.
Those tracks get no `raw_payloads` row; the album's own stored response holds them, which is
what `backfill` re-derives them from.

`AlbumFetcher` (`app/albums.py`) is the shared half: an artist walk and a label
search differ only in where the album ids come from, so everything after that — batched
album reads, track lists, the optional per-track ISRC fetch — lives there. Persistence does
not, because an artist walk records `artist_albums` edges and a label search has none.
It also steps over albums that cannot be read: a failed batch is re-read one album at a time, an
album is stored whole or counted in `albums_failed`, and `MAX_CONSECUTIVE_FAILURES` in a row raise.
The row (`FailureStreak`) belongs to the use case, so a deepen run counts it across artists. An
artist with `albums_failed` gets no `catalog_completions` row; one with only `*_missing` does.

## Incremental sweeps and stopping

A sweep must survive a rate limit measured in a rolling 30-second window, so nothing assumes one
run finishes. `library playlists` and `library deepen` resume by re-running the same command;
`scrape artist|label` resume with `task resume`; the other library sweeps start over. There is no
cursor: `album_completions` records per `AlbumProfile` when an album was last stored in full, and
`completed_albums(..., since)` is what a walk skips (`deepen` passes its stale cutoff, a resumed
task its own start, a new scrape nothing). A skipped album still gets its `artist_albums` edge and
its provenance (`link_stored_albums`). Before the first batch of real work `check_after` lets a
budget pass, or a slice smaller than the listing would never advance.

The storage behind the ports must keep this rule: `playlists.items_snapshot_id` records the snapshot whose items are actually stored, written only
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
the manager's `cli/runner.py`, an exhausted quota, or a spent `RunLimits` budget — and use cases consult it
**between** units of work, never inside one. A stopped run closes its task as `partial` with its
counters; `failed` exits 1, `partial` exits 0, because committed work plus a repeatable command
is not an error. `QuotaExhaustedError` (domain) is what lets the application layer tell "the
allowance is spent" from "the request was wrong" without importing infrastructure. Pass its `resets_at` along with
`StopReason.quota`: `StopController.resets_at` tells whoever runs the scrape when to go on.

Budgets are checked here rather than raised from the client so they can never truncate an item;
the request count comes through the narrow `RequestMeter` port, which `SpotifyHttpClient`
satisfies structurally.

A `ProgressReporter` starts from zero at every attempt: a resumed run first reports what earlier attempts did.

What `deepen` owes is the application's side: [sweeps](../../docs/agents/sweeps.md).

## Discogs collection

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
requests, so the manager's `discogs_context` fails without a token, before a task exists; pass `needs_token=False`
for offline work. The library prints and logs no stored Discogs content; the application shows it in
its private web interface only, see [the Discogs API notes](../../docs/discogs_api.md).
