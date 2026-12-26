# Data model

## Schemas

One database, one PostgreSQL schema per source, one that brings them together and one for the
history of runs:

| Schema | Contents | Filled by |
|---|---|---|
| `ops` | `tasks`: every run of every source, and every catalog build; the [job queue](jobs.md), its settings, the state of the builds and the outbox of [messages](jobs.md#messages-to-the-user) | all of them |
| `spotify` | Everything from Spotify, its provenance and your login | `scrape`, `library`, `auth` |
| `discogs` | Discogs artists, labels, masters and releases | `discogs` |
| `bandcamp` | Bandcamp accounts and releases | `bandcamp` |
| `catalog` | The same artists, labels, releases and tracks linked across sources | `catalog build` |
| `curation` | Your own data about catalog entries: [tags, notes, favourites, hidden](#your-own-data-schema-curation) | the web interface |
| `published` | Views of the tracks for other projects, and the search functions | migrations |
| `public` | Enum types, `alembic_version` and the `blue_tracks` view | migrations |

Apart from the shared journal in `ops`, a source never writes to another one's schema, and only `catalog build` reads them all. Raw SQL
must name the schema. `public.blue_tracks` reads `spotify` only and is not connected to `catalog`.

## Identity (schema `spotify`)

Primary keys are surrogate `bigserial` values, and provider ids live beside them:

```
artists(id bigserial PK, name, popularity, followers_total, is_stub, …)
artist_external_ids(source, external_id) PK, artist_id FK, uri, href, external_url
  UNIQUE (artist_id, source)
```

The same shape holds for `albums`, `tracks` and `playlists`. An entity therefore has an identity
of its own, independent of Spotify's id. These tables hold Spotify data only: Discogs and Bandcamp
have schemas of their own, keyed by their own ids, and are linked in [`catalog`](#catalog-schema-catalog).

`UNIQUE (source, external_id)` means one provider id maps to exactly one entity, and
`UNIQUE (entity_id, source)` means an entity has at most one id per provider.

Writes always key off the provider id — it is the only thing the API gives us. Resolving it to an
internal id is what `uyemanager/infra/db/identity.py` does, batched and cached per unit of work.

`isrc`, `upc` and `ean` stay as ordinary columns: an ISRC identifies a *recording*, and the same
recording on two releases yields two tracks sharing one ISRC, so it cannot be an identity.

Enumerations are native PostgreSQL types.

The tables of the next section live in the PostgreSQL schema `spotify` (`spotify.artists`, …). The enum types,
`alembic_version` and the `blue_tracks` view stay in `public`; the view reads the `spotify`
tables and keeps its columns, because another project queries it. Its `versions` list the Spotify
releases of a track, each with its explicit flag, and its ISRC when it is known. Artists are listed
by position, then by id, so `catalog_id` stays the same between queries.

## Tables

| Table | Contents |
|-------|----------|
| `artists` | Name, URI, links, `popularity`, `followers_total`, `is_stub`, timestamps |
| `genres` / `artist_genres` | Genre dimension and the artist ↔ genre edges |
| `artist_images` | Artist images, widest first |
| `albums` | Type, track total, release date (raw, normalised and precision), label, popularity, UPC/EAN/ISRC, restriction reason |
| `album_images`, `album_copyrights`, `album_markets` | Album child collections |
| `album_artists` | Artists credited on the release, with their order |
| `artist_albums` | Edge from `/artists/{id}/albums`, carrying `album_group` |
| `album_tracks` | Every album that lists a track, with its disc and track number there |
| `tracks` | The album it was last written with, disc and track number, duration, explicit flag, playability, popularity, preview URL, ISRC/EAN/UPC, `linked_from_id` |
| `track_artists`, `track_markets` | Track child collections |
| `raw_payloads` | Verbatim API responses keyed by `(entity_type, entity_id, source, endpoint)`, with a replay cursor |
| `playlists` (+ `playlist_external_ids`, `playlist_images`) | Name, owner, snapshot, visibility |
| `playlist_tracks` | A playlist's contents by position, with `added_at` and `added_by_id` |
| `oauth_tokens` | Your Spotify authorization and what is shown of it: display name, when it was made, a refused renewal — see [Authorization](auth.md) |
| `rate_limits` | The newest quota refusal per endpoint group, with when it resets |
| `catalog_completions` | Which artists have had a full catalogue walk, per source and profile |
| `album_completions` | When an album was last stored in full, per profile (market, tracks, full tracks) |
| `task_entities` | Which task saw which entity, in what role — accumulated across runs |

## Tasks (schema `ops`)

`ops.tasks` holds one row per run, whatever its source. `source` and `kind` say what it was asked to
do, `target` is the thing it was pointed at, and `params` is a JSONB blob holding everything else:
market, include groups, the flags in effect. `status`, `counters` and `error` say how it went.

| `source` | `kind` | `target` |
|---|---|---|
| `spotify` | `artist_catalog`, `followed_artists`, `saved_tracks`, `saved_albums`, `my_playlists`, `playlist`, `deepen`, `label` | depends on the kind |
| `discogs` | `artist_catalog`, `label` | the Discogs id |
| `bandcamp` | `account`, `release`, `artist`, `label` | a URL or a searched name |
| `catalog` | `catalog_build` | none |

A CHECK allows exactly these pairs. A new kind needs a migration of that CHECK and an entry in
`TASK_KINDS` (`uyecat/domain/models.py`).

- Counters are committed in the same transaction as the data they count. A resumed task adds to
  them; `attempt_counters` holds the last attempt alone. What an attempt lacked or passed over
  (`*_missing`, `*_failed`, `*_skipped`, `truncated`) does not add up, so it is only there.
- Discogs and Bandcamp tasks also count `requests`. Running a finished Discogs collection,
  `bandcamp account` or `bandcamp label --account-url` again is a `succeeded` task with zero of them.
  `bandcamp release` always fetches, and `artist` and `label` by name repeat their searches.
- Ctrl-C, a budget or a spent allowance gives `partial`, an error gives `failed` with its text. An
  unexpected error outside Spotify is recorded by its type only, since its text may quote stored data.
- A run that cannot begin (a malformed URL, a fetcher that is not ready) leaves no task.
- A catalog build writes its task outside its own transaction, so a build that was rolled back is
  still in the history.

`parent_id` links each full artist scrape to the deepening task that selected it. An interrupted
`library deepen` therefore keeps the artists it finished, each with its own status and counters. It is
also what tells an artist asked for from one met on the way: `library deepen` takes no artists from
tasks with a parent.

The journal is history. Where a collection goes on from is the business of `discogs.sync_state` and
`bandcamp.sync_state`.

## Provenance: `task_entities`

Each source has a `task_entities` table in its own schema. This section describes
`spotify.task_entities`; the [others](#provenance-in-discogs-and-bandcamp) follow the same rules.

Every artist, album and track written during a task gets a row here, so you can always ask which
job brought an entity in — and, from the other side, exactly what a given task produced.

Each link carries a **role** and, where the provider says so, an **`added_at`**:

| Role | Meaning |
|---|---|
| `target` | What the task was pointed at — the artist of `scrape artist`, the playlist of `library playlist` |
| `member` | An item of the collection the task enumerated — a liked track, a followed artist, a saved album |
| `discovered` | Pulled in transitively — credits, an album walked from an artist, a track inside a playlist |

`member` is what replaces a `saved_tracks` table: "what is in my library" is "what a `saved_tracks`
task linked as a member", and `added_at` says when it got there. Roles only ever get *more*
specific, so the order in which a task writes its links cannot demote one.

**Links accumulate.** Entities are shared between tasks: an artist scraped by `artist_catalog`
today may also turn up in a playlist sweep tomorrow. Both tasks keep their own row.

Because every run is a new task, "what was in my library on date T" is "what task X linked", and
un-liking shows up as a diff between two tasks of the same kind. No `removed_at` needed.

### What is in the library now

A scan that reads a listing to its end records in `params.listed_at` when that attempt began, also
when a playlist on the way could not be read. For each kind of scan, what is in the library is what
was last seen (`last_seen_at`) since the newest such time; an unfinished scan since then adds what it
saw and takes nothing away. A succeeded task without the param counts from its `started_at`. Before
there is any such scan, everything ever seen counts. A scan of one's own playlists alone decides only
about them. The rest is what was there earlier. The web interface and the API read the library this
way; `library deepen --from` still takes the artists any scan has seen.

This is wrong when the last complete scan is old, since what was removed since then still counts, and
for a task stored before `listed_at` that was interrupted and resumed days later.

- Writes go through `ON CONFLICT (task_id, entity_type, entity_id) DO UPDATE SET last_seen_at`.
  `first_seen_at` is never rewritten.
- Unlike images, copyrights, credits and markets, this table is **not** a child collection of the
  entity and never takes part in the delete-then-insert that refreshes those. An entity upsert can
  only ever add rows here.
- The one removal path is the cascade from deleting the task itself; the entities survive.

Because the table is polymorphic it cannot carry foreign keys to `artists`/`albums`/`tracks`, so
deleting an album (and cascading to its tracks) would leave dangling rows behind. Entities are not
deleted in normal operation.

```sql
-- Which tasks found this artist?
select t.kind, t.started_at, e.first_seen_at
from spotify.task_entities e
join ops.tasks t on t.id = e.task_id
join spotify.artist_external_ids x on x.artist_id = e.entity_id and x.source = 'spotify'
where e.entity_type = 'artist' and x.external_id = '4Z8W4fKeB5YxbusRsdQVPb'
order by t.started_at desc;

-- What did this task produce?
select entity_type, count(*) from spotify.task_entities where task_id = '...' group by entity_type;
```

### Provenance in Discogs and Bandcamp

`discogs.task_entities` and `bandcamp.task_entities` hold `(task_id, entity_type, entity_id)`, `role`,
`first_seen_at` and `last_seen_at`. `entity_id` is the source's own id.

| | `entity_type` | `target` | `member` | `discovered` |
|---|---|---|---|---|
| `discogs` | `artist`, `label`, `master`, `release` | The artist or label collected | Releases it lists, editions of listed masters included | Masters, credited artists, labels |
| `bandcamp` | `account`, `album`, `track` | The account, or the single release | Releases the account lists, and those `artist` finds on other sellers | Sellers |

Albums and tracks on Bandcamp are separate id spaces, so `album` and `track` are the two types of
release; the tracks of an album are not linked. A run links what it listed or fetched itself: an
`account` or `label` re-run with nothing left to do links its target only, while `artist` also links
the already stored releases its search finds on other sellers. A catalog build links nothing.

## Backfilling from stored payloads

`raw_payloads` is not just an archive: `uyecat backfill` replays every stored response
through the current schemas and mappers and re-upserts the result. No API calls, so it works with
an exhausted quota.

```bash
uyecat backfill --dry-run           # report without writing
uyecat backfill                     # apply
uyecat backfill --endpoint /me/tracks
```

Use it when a mapper learns to read a field the payloads already contained, and once after the
upgrade that added [`album_tracks`](#a-track-can-be-on-several-albums). It fills in attributes and
the links between albums and tracks — it creates no task and writes no provenance links, because it
discovers nothing new; the entities keep the links of whatever task first fetched them. Running it
twice changes nothing.

Payloads are read oldest first, a page at a time. An entity that several payloads of a page carry is
written once, as the newest of them has it, together with its images, credits and markets; a field
that only an older payload carried is kept, and so is every album that lists a track. The result is
what replaying them one by one would leave. The counts in the report are of what the payloads
carried, so an album found in ten saved tracks counts ten times.

Ctrl-C lets the page in hand finish and be stored. There is no bookmark: a new run reads the payloads
from the beginning.

Its reach is bounded by what was stored: an entity whose payload was never saved (or was saved with
`UYECAT_STORE_RAW_PAYLOADS=false`) can only be recovered by scraping it again.

It also puts back what the payloads say, whatever is stored now. After runs with
`UYECAT_STORE_RAW_PAYLOADS=false` the rows are newer than the payloads, and a backfill returns those
rows, `fetched_at` included, to the older values. Payloads are deliberately not compared with
`fetched_at`: an album seen inside a track moves it too, though that copy lacks most columns, so a
comparison would skip the full album that has them. Scrape the entities again, or do not run a
backfill over them. The Bandcamp backfill does compare, since only a whole document sets
`fetched_at` there, and skips a document older than its row.

`uyecat backfill --source discogs` replays `discogs.raw_payloads` (artists, labels and releases)
the same way, a page per transaction, and sends no request, so it needs no token. Only a full fetch
sets `fetched_at` in Discogs too: a row fetched after its response is skipped and counted, as is a
response that cannot be read. A replayed row keeps its fetch time, a release recorded as gone stays
gone, and the artists, labels and masters a release names are only stubbed where unknown. The
report and the log carry counters and ids, never stored content.

### Simplified albums never overwrite full ones

A track embeds a *simplified* album: name, type, release date, images and artists, but no `label`,
`popularity`, `copyrights` or `external_ids`. Writing one through the ordinary album upsert would
null those out on an album fetched in full, so it goes through `upsert_album_stubs`, whose row
dictionary omits the columns it does not know. `_upsert` builds its `SET` clause from the keys
present, so the missing columns are never touched.

`raw_payloads` deliberately has no `task_id`: it is a cache of the latest response per endpoint,
overwritten on every fetch, not an entity a task discovered.

### A track can be on several albums

With a market set, Spotify may answer an album with a substitute for a track that is not available
there, and the substitute can be a track of another release (`linked_from_id` then names the one
replaced). Copies of one album share track ids too. `album_tracks` therefore has a row for every
album that lists a track, and that is the table to ask for the tracks of an album. `tracks.album_id`
is only the album the track was last written with; `public.blue_tracks` reads that one.

- `disc_number` and `track_number` are those the payload gave, and are not part of the key: a
  substitute may carry the numbers it has on its own release, so two tracks can share a position.
- Links accumulate. A saved track or a playlist item names one track of an album, never the whole
  list, and another market lists other tracks, so writing an album again removes nothing. An album
  read for two markets may therefore show more tracks than its `total_tracks`.

**After upgrading to revision `ab1200000018`**, run `uyecat backfill` once. Until then a track had one
album, so the last one written took it from the others (about 1% of tracks in December 2026). The
migration can only copy the album each track still has; the backfill reads the rest from the stored
responses, with no requests. An album without a stored response gets its tracks back when it is
scraped again. The same goes for upgrading again after a downgrade, which drops the table.

## Two kinds of artist link

`album_artists` records who is **credited on the release**. `artist_albums` records that a release
showed up in an artist's own `/artists/{id}/albums` listing, and carries `album_group`
(`album`, `single`, `compilation`, `appears_on`). A feature on someone else's compilation appears in
the second table but not the first.

## Collaborators

Artists encountered only as credits are written as placeholders: ID, name, URI, `is_stub = true`.
They are written with `ON CONFLICT DO UPDATE ... WHERE is_stub`, so a placeholder can refresh another
placeholder but never overwrite an artist that was scraped in full. Scraping that artist later fills the row in and clears the flag.

## Idempotency

- Provider ids resolve to the same internal id every time, so re-scraping never duplicates an
  entity or renumbers it.
- Parent rows (`artists`, `albums`, `tracks`, `playlists`, `raw_payloads`, `ops.tasks`) use
  `INSERT … ON CONFLICT DO UPDATE`.
- Child collections are deleted and re-inserted for the parents being written, so a release that
  loses an image or a copyright line does not keep a stale row.
- `artist_albums` and `album_tracks` are upserted and never cleared.
- `task_entities` only ever grows, so a re-run adds provenance instead of replacing it.
- Work is committed in batches — per 20 albums for `scrape artist` and `scrape label`, per 200 items (or per playlist)
  for a library sweep — so an interrupted run leaves finished work behind.
- `album_completions` lets `task resume` and `library deepen` pass over albums stored already. The
  edge to the artist and the provenance of everything on the album are still written.

## Discogs (schema `discogs`)

Discogs rows are keyed by Discogs' own integer ids (no surrogate ids, no `*_external_ids`):
`artists`, `labels` (with `parent_label_id`), `masters`, `releases` (nullable `master_id`) and the
release children `release_artists`, `release_labels` (with `catno`), `release_formats`,
`release_identifiers`, `release_tracks`, plus `raw_payloads`, `sync_state` and `release_listings`.

- **Stubs.** An entity seen only as a reference has `is_stub = true` and `fetched_at IS NULL`; a
  CHECK keeps the two in step, so every fetched row has `fetched_at`. A stub may refine another
  stub but never touches a fetched row.
- **Children** are keyed by position (`release_id, position`; tracks by `sequence`), so a release
  can credit one artist twice or carry one label with two catalogue numbers. Reference columns
  are nullable (Discogs id 0 or missing); the name is always kept.
- **Barcodes.** `release_identifiers.value` is verbatim; `barcode_normalized` holds digits with
  leading zeros stripped (`domain.barcodes.normalize_barcode`) for `Barcode` identifiers only, so
  UPC-12 and EAN-13 compare equal. Indexed, as are `release_labels.label_id`,
  `release_artists.artist_id` and `releases.master_id`.
- **Resuming.** `sync_state(target_type, target_id)` holds `next_page`, `total_pages` and the
  started/completed/updated times. `release_listings` links each target to the releases its
  listing showed (stubbing unknown ones), written together with the page, so releases still to
  fetch are the listed ones with `is_stub`.
- **Masters and gone entities.** `master_listings` links targets to the masters a listing showed;
  `masters.versions_next_page` / `versions_completed_at` record how far `/masters/{id}/versions`
  got, once per master. An artist sharing a master with another one gets the editions stored by that
  walk from `releases.master_id`. `releases.gone_at` / `masters.gone_at` mark a 404 (deleted or
  merged) so it is not asked again. `--refresh` restarts `sync_state.next_page` and
  `versions_next_page` and nothing else.
  `--force` clears `gone_at` too and sets `sync_state.refetch_before`, which makes earlier fetches
  due again.
- **Odd values.** NUL characters are removed from every response, stored payload included, as
  PostgreSQL holds none. A year, quantity, id or duration too large for its column is NULL; the
  payload keeps the number.
- `fetched_at` records data age; whatever [shows Discogs data](catalog.md#discogs-data) shows this
  date with it.

## Bandcamp (schema `bandcamp`)

Keys are Bandcamp's own numeric ids, and **albums and tracks are separate id spaces**:

- `accounts` (`is_label`, `host`, `name`, `location`), a band or label.
- `releases`, primary key `(item_type, id)` with `item_type` `album` or `track`. `account_id` is the
  seller; `artist` is free text kept apart, since on a label's account they differ. Also `title`,
  `release_date`, `upc` (as given) and `upc_normalized` (indexed, `domain.barcodes.normalize_barcode`),
  `label` (free text), `art_id`, `url`, `gone_at`, `is_feature` (artist matched only as a
  guest/remix on another account).
- `tracks` (keyed `(item_type, release_id, sequence)`, with `track_id`, `number`, `artist`, `isrc`,
  `duration_seconds`), `release_tags`, `account_listings` (which releases an account's listing showed),
  `raw_payloads` (the verbatim document per entity), `sync_state` (next listing page per account,
  `refetch_before` set by `--force`).
- Stubs follow the Discogs rules (`is_stub` / `fetched_at`, a stub never overwrites a fetched row).
  `releases.gone_at` marks a release the source no longer has, so it is not asked again until
  `--force`.

## Catalog (schema `catalog`)

Built from the three source schemas by `catalog build`; the rules are in [Catalog](catalog.md).

| Table | One row is |
|---|---|
| `artists`, `labels` | An artist or label, with one display name |
| `release_groups` | An album as a work: title, type, earliest known year |
| `releases` | One edition of a group: year, date, barcode, country, formats (Discogs), popularity and cover (Spotify), buy URL and tags (Bandcamp) |
| `group_artists` | A credit of a group, in order; `role` is `main` or `appearance`. `artist_id` is NULL for "Various" |
| `release_labels` | A label and catalogue number of an edition |
| `artist_links`, `label_links`, `group_links`, `release_links` | Which source record belongs to which entry, with method, confidence and status |
| `match_decisions` | Your word on one pair of source records |
| `tracks` | A recording, shown as one of its source tracks, with its tags and labels |
| `track_links` | Which recording a source track is, and by what method |
| `track_releases` | A Spotify album or Bandcamp release as that source describes it. `is_main` marks one per group |
| `track_release_items` | A track on such a release, by position |
| `track_facets` | A tag or label with its usual spelling and number of recordings |
| `changes` | A transaction that changed what the build reads, since the last build |
| `build_state` | The last build: when, and with which version of the rules. At most one row |

**Links and decisions.** Links are the result of a build, and the next one may change them. A
source record has exactly one link that is `auto` or `confirmed`: the entry it belongs to.
`pending` links come on top and are only suggestions, so always filter them out
(`status <> 'pending'`). Decisions are yours: a build reads them and never writes them, and
`db reset` carries them across. They name source keys, not catalog ids.

**Ids are stable.** A rebuild keeps an entry's id while its members stay together. On a merge the
id with more members survives, on a split the larger part keeps it, and a retired id is never
reused. For a lasting reference store a source key.

**`added_at`** of an artist, label, group, release or track is when a run first saw one of its source
records ([Catalog](catalog.md#when-an-entry-was-added)). An index on `(added_at, id)` serves "newest first"
page by page.

**Names** of artists, labels and groups are indexed twice for the interface: by
`published.fold(name) COLLATE "C"`, the order of a list by name, and by the words of
`published.search_words(name)`. The first kind is not in the models, see `migrations/env.py`.

There are no foreign keys to the source schemas, so the catalog can be rebuilt on its own. A build
writes only the rows that differ.

**Changes.** A trigger on every table the build reads, and on `match_decisions`, adds a row to `changes`,
one per transaction and origin (a source, or `decisions`). A build removes the rows it could see, so a
change committed while it ran stays for the next one.

**The track tables** hold Spotify and Bandcamp data only, enforced by a CHECK on `source`, because they
are for [display](published.md). `release_id` and `group_id` in `track_releases` have no foreign key.
Track links have no `pending` rows.

### Views

Both are plain views over the tables above and need no refreshing. They contain Discogs content
without its fetch date, so they are for queries inside the database,
[not for display](catalog.md#discogs-data).

`catalog.artist_discography` has one row per `(artist_id, group_id)`: `artist_name`, `title`,
`type`, `year`, `role`, `editions` (how many releases the group has), `labels` (distinct names over
all editions) and `source_ids`, for example `{"spotify": ["…"], "discogs": ["master:5"]}`.

`catalog.label_discography` has one row per `(label_id, release_id, catno)`: `label_name`,
`group_id`, `title`, `artists` (main credits, in order), `year` (of the edition), `format`,
`country` and `sources`. A release with two catalogue numbers on a label has two rows.

```sql
-- One artist, found by its Spotify id.
select year, title, type, role, editions, labels
from catalog.artist_discography
where artist_id = (
    select artist_id from catalog.artist_links
    where source = 'spotify' and source_key = '0uCCBpmg6MrPb1KY2msceF' and status <> 'pending'
)
order by role desc, year, title;

-- One label, found by its Discogs id.
select catno, artists, title, year, format, country, sources
from catalog.label_discography
where label_id = (
    select label_id from catalog.label_links
    where source = 'discogs' and source_key = '1234' and status <> 'pending'
)
order by year, catno;
```

## Your own data (schema `curation`)

| Table | One row is |
|---|---|
| `marks` | A source record with a favourite or hidden flag or a note |
| `tags` | A tag of a source record; `tag_key` is the case-folded tag |

It belongs to artists, labels, releases as works (`group`) and tracks. Rows name source keys, as
match decisions do, because catalog ids change. The rules:

- A change is written for every record the entry is made of, and an entry has what any of its records
  has. A record linked to the entry later gets no row of its own.
- When entries become one, the result has the tags and flags of all of them, and every distinct note,
  the oldest first.
- When an entry splits, each part keeps what it had while they were one.
- A record that leaves the catalog keeps its rows, and they apply again when it is back.
- Tags compare case-insensitively; the first spelling stays. A tag is at most 50 characters, a note
  10,000.

**Hidden** entries are left out of the lists, the search, collaborators and label artists; a list
asked for `hidden=true` gives them alone, and their pages still open. Only the entry itself is left
out: the releases and tracks of a hidden artist stay in their lists, and the Spotify library is not
filtered. Scans also pass over hidden artists and labels: `deepen` does not owe them, and a
[repeat](jobs.md#repeats) skips them. A job made for one on purpose runs; its preview says so.

The schemas `published` and `public` show none of it. The application needs only to read and write
rows of the two tables.

## What `db reset` keeps

`db reset` drops all seven schemas and recreates them empty, the queue of jobs and the task history included. Five
tables come back with their rows: `spotify.oauth_tokens`, `catalog.match_decisions`, `ops.settings`,
`curation.marks` and `curation.tags`. They are first copied to the schema
`db_reset_stash`, which no migration touches and which is dropped once the rows are restored. If
the reset fails after dropping the tables, the copy stays and the next `db reset` restores it.
`db downgrade` has no such protection: going below `ab1200000026` drops your own data, below
`ab1200000009` the decisions,
and below `ab1200000023` the job queue with its settings.
Going below `ab1200000011` is refused, and changes nothing, while `ops.tasks` holds tasks of a source
other than Spotify: the older schema has no place for them. Going below `ab1200000016` is refused the
same way while it holds `bandcamp artist` or `label` tasks. `db reset` erases them on purpose.

## Raw payloads

Every response is stored as JSONB alongside the normalised tables. A new field in the Spotify API
can therefore be backfilled with SQL instead of a second scrape. Set
`UYECAT_STORE_RAW_PAYLOADS=false` to turn this off; the payloads already stored then grow outdated,
and a [backfill](#backfilling-from-stored-payloads) would bring their older values back.

Bandcamp keeps the newest document of each account and release as text, not of listing or search
pages. `UYECAT_BANDCAMP_STORE_RAW_PAYLOADS=false` turns that off.
