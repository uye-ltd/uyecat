# Bandcamp

## What exists

Paths starting `uyecat/` are under `server/packages/uyecat/src/`, those starting `uyemanager/`
under `server/src/`, and `tests/` is `server/tests/` or the tests of the library.

- `uyecat/domain/bandcamp.py`, `uyecat/domain/bandcamp_ports.py`: entities and the contracts.
- `uyemanager/infra/db/bandcamp/` and the `bandcamp` schema (migration `ab1200000008`): accounts, releases,
  tracks, tags, listings, raw payloads, sync state. See [Data model](data_model.md).
- `uyecat/app/scrape_bandcamp.py`: the use cases. Account run: the account, its listing page by page,
  then unfetched releases in small commits. Re-running the same command resumes; `--force`
  restarts and refetches everything; `--refresh` re-walks the listing and fetches only new or
  unfinished releases; `--max-requests` / `--max-releases` and Ctrl-C stop cleanly; releases
  that are gone are remembered (see below). A release that fails to fetch or parse (or is listed
  without a URL) is counted in `releases_failed` and stepped over: the run ends `partial` and the
  next run tries it again; five failures in a row end the run as `failed`. A refused access
  (`BandcampBlockedError`) ends the run as `failed` at once, keeping what was committed, and is
  never retried (the only second attempt is the optional TRAWL fallback below, inside the same
  fetch).
- After a stopped run, `task resume <id>` is the way to go on after `--force` and for
  `bandcamp artist`. Re-running a `--force` command starts over. Re-running an `artist` or `label`
  command repeats the searches; `--account-url` spares the account search, but `artist` still
  searches for releases.
- A request budget only takes effect once the run has stored something. So a run may spend a few
  requests more than `--max-requests`, but it does not stop with nothing done.
- Accounts are read from `/music`, whatever URL of the account's host `bandcamp account` is
  given; a query string such as `?filter_band=` is ignored. An account with one release redirects
  `/music` to that release. It is collected like any other account.
- `bandcamp artist <name>` resolves the account through Bandcamp's public search, walks that
  account, then searches albums and standalone tracks (tracks with no parent album) and fetches
  matching releases from other accounts too. `bandcamp label <name>` resolves the account and
  walks its entire listing, which is how a label's own catalogue is collected.
- The account is chosen by name, ignoring case and punctuation: an equal name beats one that
  merely contains the other as whole words ("Au" is not in "Autechre"). Among those, `label`
  prefers label accounts and `artist` the others (a preference only, since not every label is
  flagged as one). If no name matches, the run fails instead of taking the first search result;
  `bandcamp search artist|label <name>` lists the candidates and `--account-url` picks one.
- `bandcamp search artist|label <name>` prints live account candidates without writing.
  `--exact`, `--account-url` and `--account-id` pin the account for `artist`/`label`; the
  resolved account and external search hits are saved on the task, so `task resume` does not
  repeat the searches. Search reads Bandcamp's HTML result pages, 18 hits each,
  following the page list (a request carries an empty `identity` cookie unless one is
  configured, as a search without any is answered with a challenge).
  Bandcamp serves at most 100 albums, 100 accounts and 500 tracks per query; reaching that is
  reported through `searches_capped` / `search_capped`. A page that is not a results page is an
  error, not an empty search. A run can be stopped between search pages; an unfinished search
  is not saved and is repeated on resume.
  Artist search defaults to main credits and collaborations (the artist is one of the names in
  a list such as "A & B" or "B feat. A"); `--strict` keeps only exact main
  artist matches, while `--with-features` also includes title-only guest/remix matches and marks
  those releases `is_feature = true` (reported as `feature_releases`). One already stored is marked
  too, and that run counts it in both `releases_skipped` and `feature_releases`.
- `bandcamp status [--account <id|name|host>]` shows stored accounts and their listing
  progress/counts locally. Long runs draw a progress bar (`--output-format json` suppresses
  it); artist reports include `search_hits`, `external_releases`, `searches_capped` and
  `releases_skipped`. A task whose search hit a cap carries `search_capped = true`
  in JSON and an explicit warning/hint in text output.
- Every run that begins is a task in `ops.tasks` with links in `bandcamp.task_entities`;
  `task resume` continues one. A malformed URL, `--account-url` included, is refused before a task
  exists.
- `uyecat/infra/bandcamp/`: `client.py` owns HTTP pacing, retries and refusal/quota mapping, `fetcher.py`
  turns locators into account, listing and release URLs, `parser.py` reads the JSON data
  attributes and JSON-LD embedded in Bandcamp pages, and `factory.py` wires them. The listing
  parser merges `data-client-items` with rendered `data-item-id` items, reads next-page links
  when a listing is paginated, and refuses a page that links to releases without readable item
  data instead of recording an empty listing. A release page without `data-tralbum` falls back
  to `data-embed` plus JSON-LD (metadata, date, label, UPC, tags and tracks when present).
- Only public web servers are asked (`guard.py`), since an address may come from anybody: `https`,
  a host name that resolves to public addresses alone, no port and no credentials. Every redirect is
  checked before it is followed. Custom domains are allowed, so there is no list of hosts. An `http://`
  URL is refused. The host is resolved again by the HTTP client, so a name that changes its address
  in between would pass; TRAWL follows redirects itself, so only where it ended up is checked.
- `UYECAT_BANDCAMP_*` settings (rate, timeout, retry ceiling, raw payloads, `user_agent`,
  `cookies`, `trawl_url`, `trawl_timeout`). An empty `user_agent` uses a browser-like default,
  because Bandcamp redirects a plain client back and forth between an account's own domain and
  `*.bandcamp.com`; `cookies` adds to the cookie jar (a `name=value; ...` header string or a JSON
  object; a value starting with `{` that is not valid JSON is a configuration error). They are sent
  only to `bandcamp.com` and its subdomains, never to an account's own domain, which redirects to
  `*.bandcamp.com` anyway. When `UYECAT_BANDCAMP_TRAWL_URL` is set (for example
  `http://trawl:8191`), a direct Bandcamp request answered with a refusal or challenge is retried
  once through TRAWL's native `POST /scrape` endpoint, with `trawl_timeout` seconds as its
  `maxTimeout` (our own timeout is that plus a margin); normal requests still go straight to
  Bandcamp. The cookies go in the request's `cookies` field, since TRAWL drops a `Cookie` header,
  and a challenge page it returns is still a refusal. A failure of TRAWL itself (unreachable, an
  error answer, no page) is an ordinary failure, not a refusal: for a release it counts in
  `releases_failed`.
- `uyecat backfill --source bandcamp` replays stored account and release documents through
  the current parser, preserving the original fetch times and writing no task or provenance.
  Documents it cannot read, or older than the stored row (a later run with raw payloads off), are
  skipped and counted in `payloads_skipped`.

## Redirects and accounts on their own domain

Redirects are followed by hand. Each one is paced and counted as a request. There are at most
five. Accounts served from their own domain (for example `wrwtfww.com/music`) redirect to
`*.bandcamp.com` and work like any other account: the page carries the same Bandcamp data
attributes and the listing's relative links are resolved against the page they came from.

## When a release is gone

A release is recorded as `gone` only when:

- Bandcamp answers 404 or 410;
- or a Bandcamp page answers without the release, or with another one.

A page that is not Bandcamp's at all is a failure. The release stays due.

A search hit names no seller. If a release found by `bandcamp artist` on another host is gone
and neither a stored release nor a stored account of that host gives the seller, it is only
counted in `releases_gone`, nothing is stored, and a later run asks about it again.

## The two extension points

Both are written so the source can be pages, an official API or an export file: the interface
contains no HTML notion.

- `BandcampFetcher.fetch(locator) -> BandcampDocument`: a locator (kind account / listing /
  release, a URL-like string, a page number) in, a text document out. It owns the transport,
  the rate limit (`requests_per_second`), the timeout and `request_count`.
- `BandcampParser`: `parse_account`, `parse_listing`, `parse_release` and
  `parse_search_page`, document in, domain object out. Search reads Bandcamp's HTML results
  (pagination counted from `ul.pagelist`); hits are account, album and track references, with
  track hits carrying `album_id` or `album_name` when they belong to an album.

The full contract (what `None` means, which errors to raise, how listing pagination works) is in
the docstrings of `uyecat/domain/bandcamp_ports.py`. Two points deserve repeating:

- **Tolerate gaps.** Live data has nulls and missing fields that recorded samples do not. Return
  `""`, `None` or an empty tuple; never fail a release because an optional field is absent.
- **Albums and tracks are separate id spaces.** A release is `(item_type, id)`; the seller
  (`account_id`) and the artist (free text) are different facts.

## Adding another implementation

1. Write a class satisfying each port in `uyecat/infra/bandcamp/` (do not import
   `uyecat/infra/spotify` or `uyecat/infra/discogs`), or replace the concrete fetcher/parser there.
2. Return them from `open_bandcamp` in `uyecat/infra/bandcamp/factory.py`, the only place that chooses
   implementations. Close anything they hold when the context exits.
3. Keep recorded samples under `server/packages/uyecat/tests/uyecat_tests/bandcamp/` with the parser tests, including documents
   with fields missing. The use-case tests with fakes (`tests/db/test_scrape_bandcamp.py`) need
   no change.

`tests/db/test_bandcamp_cli.py` exercises the wired implementation end to end.
