# Bandcamp

**Status: scaffold only.** Everything around Bandcamp exists and is tested; the two pieces that
would actually read Bandcamp do not. `bandcamp account|release <url>` exits 1 with an explanation
before it requests or stores anything.

## Why

Bandcamp's [Acceptable Use and Moderation Policy](https://get.bandcamp.help/en/articles/15263124-bandcamp-s-acceptable-use-and-moderation-policy)
forbids automated collection. Until Bandcamp gives written permission, this code sends no request
to Bandcamp: no URLs of its APIs, no page selectors, no parsing and no workaround for any
protection are included, and none must be added without that permission. What the permission
covers (pages, an official API, an export) decides which implementation is allowed.

## What exists

- `domain/bandcamp.py`, `domain/bandcamp_ports.py`: entities and the contracts.
- `infra/db/bandcamp/` and the `bandcamp` schema (migration `ab1200000008`): accounts, releases,
  tracks, tags, listings, raw payloads, sync state. See `docs/data_model.md`.
- `app/scrape_bandcamp.py`: the use cases. Account run: the account, its listing page by page,
  then unfetched releases in small commits. Re-running the same command resumes; `--force`
  restarts; `--max-requests` / `--max-releases` and Ctrl-C stop cleanly; releases that are gone
  are remembered. A refused access (`BandcampBlockedError`) ends the run as `failed`, keeping what
  was committed, and is never retried.
- Every run that begins is a task in `ops.tasks` with links in `bandcamp.task_entities`;
  `task resume` continues one. With the placeholders installed nothing begins, so nothing is recorded.
- `infra/bandcamp/`: placeholder fetcher and parser raising `BandcampNotImplementedError`.
- `SPOTIFY_SCRAPER_BANDCAMP_*` settings (rate, timeout, retry ceiling, raw payloads).

## The two extension points

Both are written so the source can be pages, an official API or an export file: the interface
contains no HTML notion.

- `BandcampFetcher.fetch(locator) -> BandcampDocument`: a locator (kind account / listing /
  release, a URL-like string, a page number) in, a text document out. It owns the transport,
  the rate limit (`requests_per_second`), the timeout and `request_count`.
- `BandcampFetcher.check_ready()`: called first, before anything is recorded. It raises when there is
  nothing to run with, as the placeholder does; an implementation usually does nothing here.
- `BandcampParser`: `parse_account`, `parse_listing`, `parse_release`, document in, domain
  object out.

The full contract (what `None` means, which errors to raise, how listing pagination works) is in
the docstrings of `domain/bandcamp_ports.py`. Two points deserve repeating:

- **Tolerate gaps.** Live data has nulls and missing fields that recorded samples do not. Return
  `""`, `None` or an empty tuple; never fail a release because an optional field is absent.
- **Albums and tracks are separate id spaces.** A release is `(item_type, id)`; the seller
  (`account_id`) and the artist (free text) are different facts.

## Checklist to add an implementation once permitted

1. Keep the written permission with the project and note its scope here.
2. Implement `BandcampFetcher` and `BandcampParser` in `infra/bandcamp/` (new modules; do not
   import `infra/spotify` or `infra/discogs`).
3. Return them from `open_bandcamp` in `infra/bandcamp/factory.py`, the only place that chooses
   implementations. Close anything they hold when the context exits.
4. Honour `BandcampSettings`; raise `BandcampBlockedError` on any refusal and do not retry or
   work around it, `QuotaExhaustedError` when asked to wait longer than `max_retry_after`,
   `BandcampNotFoundError` for a missing resource.
5. Add recorded samples under `tests/fixtures/bandcamp/` and mapper tests, including documents
   with fields missing. The use-case tests with fakes (`tests/db/test_scrape_bandcamp.py`) need
   no change.
6. Delete or keep the placeholders as a fallback, and update `tests/db/test_bandcamp_cli.py`,
   which asserts the placeholder behaviour.
