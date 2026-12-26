# Discogs API notes

Read before touching `infra/discogs/` or `app/scrape_discogs.py` of the library
(`server/packages/uyecat/src/uyecat/`).

## Limits

- **A token is required.** Discogs answers 401 to anonymous requests, listings included (checked on
  2026-12-24). Without `UYECAT_DISCOGS_TOKEN` every `discogs` command, and `task resume` of a
  Discogs task, fails before any request and leaves no task.
- **60 requests a minute**, set by `UYECAT_DISCOGS_REQUESTS_PER_MINUTE`. A 429 is retried after
  its `Retry-After` (a full minute when there is none); a longer wait than
  `..._MAX_RETRY_AFTER` stops the run as `partial` instead of sleeping.
- Pages hold at most 100 items (`per_page`).
- Discogs has refused User-Agents that name a tool, so httpx's own is kept unless
  `..._USER_AGENT` is set. The token travels only in the `Authorization` header and is never
  logged or printed.

## Listings

- `/artists/{id}/releases` items are `master` or `release`; ids are in different spaces. A master
  is expanded through `/masters/{id}/versions` and only its editions are stored as releases.
- How far a master's versions are read is kept once per master, whichever artists list it. After
  expanding, a run links the stored editions of its masters to its own target
  (`releases_shared`), without requests.
- Items carry a `role` (`Main`, `Appearance`, `TrackAppearance`, `UnofficialRelease`...). Only
  `Main` is collected unless `--all-roles`. Adding `--all-roles` for an already listed artist
  needs `--refresh`, because the listing is not walked again otherwise.
- A 404 on a listed release or master means deleted or merged: it is recorded as gone, counted,
  and not requested again until `--force`.
- A 404 on a page of a listing or of a master's versions ends that listing. One page less than
  announced means that it shrank. If more are missing, or an artist's or label's listing has no
  first page, the run counts them in `listing_pages_missing` and ends `partial`. The next run does
  not ask again; `--refresh` does.
- A release that fails otherwise (a 5xx, an unexpected answer) is counted in `releases_failed` and
  stepped over; the run ends `partial` and the next one tries it again. Five in a row end the run.
- **Finding what is new.** A finished listing is not read again, so later additions need
  `--refresh`: it reads the listing and the versions of every listed master again and fetches only
  the releases not stored yet. It costs all the listing pages plus at least one request per master,
  then one per new release. What is recorded as gone is not asked for.
- **`--force`** does the same and also refetches the artist or label and every listed release, gone
  ones included. With both options the run is a `--force` one.
- Names keep their disambiguation suffix (`Artist (2)`).

## Stored responses

Responses of artists, labels and releases are kept in `discogs.raw_payloads`
(unless `UYECAT_DISCOGS_STORE_RAW_PAYLOADS=false`). `backfill --source discogs` applies the current
mappers to them without a token or a request; see
[Data model](data_model.md#backfilling-from-stored-payloads).

## Task history

Every `discogs artist|label` run is a task in `ops.tasks`, with links in `discogs.task_entities`
(see [Data model](data_model.md#tasks-schema-ops)). `task list --source discogs` and `task show` print
ids, options and counters only, and an unexpected error is stored by its type, because its text may
quote stored data. The token is in neither `params` nor `error`. `task resume` goes on from
`discogs.sync_state` in the same task; running the command again does so in a new one, except that
`--refresh` and `--force` start over each time. `discogs search` is not a task.

## Terms of use and what is shown

The API terms limit showing data that lags the site by more than **six hours**. Caching for the
application's own use is a separate allowance in the terms.

Stored data is usually older than that. By the owner's decision the private web interface, a service
for one user, shows it anyway, and every answer that carries Discogs data says when it was fetched
(every stored row has `fetched_at`). The `catalog` schema is built from Discogs too, so the same
holds for it.

Everywhere else stored Discogs content stays inside: the collecting commands print counters and ids,
`catalog review` prints an id and a link to the Discogs page, errors and logs do not quote it, and
`published` and `public` hold none. `discogs search` prints Discogs content, and it is live.
