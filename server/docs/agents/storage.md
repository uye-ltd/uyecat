# Storage, tasks and migrations

Read before changing `src/uyemanager/infra/db/`, `migrations/` or the task decorators. Paths are
under `src/uyemanager/` unless they start with `uyecat/` (the library) or name a top directory.
The tables are described in [the data model](../data_model.md).

## Identity and multi-source

One Postgres schema per source (`spotify`, `discogs`, `bandcamp`) plus `catalog`, which links them,
and `published`, the views other projects read;
enum types, `alembic_version` and the `blue_tracks` view (read by a sibling project) stay in
`public`. Raw SQL must schema-qualify. **Never connect `public.blue_tracks`, or anything else in
`public`, to `catalog`**: that would display Discogs data through the sibling project.

In `spotify`, primary keys are surrogate `bigserial`; provider ids live in `*_external_ids` with
`UNIQUE(source, external_id)` and `UNIQUE(entity_id, source)`. Only Spotify data goes there: the
other sources have tables keyed by their own ids, and cross-source matching happens in `catalog`.

The internal id is **through-going**: domain entities carry `id: int | None`, `None` until stored
and always set on reads. Writes key off `SourceId`, never `id` — it is all the API gives us.
`infra/db/identity.py` resolves provider ids to internal ones, batched and cached per
unit of work; it mints a stub row (`is_stub = true`, empty name) for ids it has not seen. Adding an
entity type means one line in its `REGISTRY`. Every lookup and cache key includes the source;
two providers can use the same external id for different entities.

`isrc`/`upc`/`ean` stay ordinary columns: an ISRC identifies a recording, so two tracks can share
one and it cannot serve as an identity.

## Discogs storage

Schema `discogs`, same declarative `Base` as Spotify (tables set `schema` explicitly), Discogs'
own integer ids as primary keys. An artist/label/master/release first seen as a reference is a
stub (`is_stub`, `fetched_at IS NULL`); stubs are written with `ON CONFLICT DO UPDATE ... WHERE
is_stub`, so they never overwrite a fetched row, while a full write always replaces one. Release
children are keyed by position, not entity id; reference ids of 0 are stored as NULL with the name
kept. `sync_state` + `release_listings` make a walk resumable: `unfetched_release_ids` is a join
of listed releases that are still stubs. `SqlWriteBase` is the Spotify-free base of the
repositories; `SqlRepositoryBase` adds identity on top. See [the data model](../data_model.md).

## Persistence

Native PG enums. Parents are upserted with
`ON CONFLICT DO UPDATE`; child collections (images, copyrights, credits, markets, genres) are
deleted and re-inserted for the parents being written. Rows shared between runs go out sorted by
their key (`_upsert`, `_insert_stubs`, `IdentityResolver`): two runs storing the same artists in different orders
would deadlock otherwise. Collaborator placeholders use
`ON CONFLICT DO UPDATE ... WHERE is_stub`, so they never overwrite a fully scraped artist. `raw_payloads` keeps the
verbatim JSON, and `uyecat backfill` replays it through the current mappers with no API
calls — that is what the table is for, so prefer improving a mapper plus a backfill over re-scraping.
Raw rows carry their source and a stable `row_id`; backfill pages by `(fetched_at, row_id)` and
commits each page independently while preserving the original fetch timestamp. The Discogs and
Bandcamp replays page by `row_id` and skip rows fetched after their payload; the Discogs one reads
responses through the `DiscogsPayloadDecoder` port (`uyecat/infra/discogs/gateway.py`). `merge`
(`uyecat/domain/harvest.py`) folds a page into one `Derived`, which must store exactly what replaying its
payloads one by one would: `tests/db/test_spotify_backfill.py` compares the two. A backfill overwrites
rows newer than their payloads (left by a run with raw payloads off) and must not compare `fetched_at`:
simplified albums move it too, so full payloads would be skipped and new columns stay empty.

`album_tracks` has every album that lists a track; read an album's tracks from there. One track id can
be on several albums (relinking, copies), and `tracks.album_id` is only the one it was last written
with, which `blue_tracks` reads. `upsert_tracks` writes the links, and they accumulate: no payload but a
whole album is a complete list, and markets differ. `merge` folds the versions of a track into one, so
it carries their links apart, in `Derived.album_tracks`.

A track embeds a *simplified* album (no `label`, `popularity`, `copyrights`, `external_ids`).
Those go through `upsert_album_stubs`, whose row dict omits the unknown columns so `_upsert` leaves
them alone; writing one through `upsert_albums` would null them out on a fully fetched album.
See [the data model](../data_model.md).

## The catalog build

The build writes differences. Each table has a temporary `next_<table>` with the rows as they should be,
and `DifferenceWriter` (`infra/db/catalog/differences.py`) makes the real one equal to it: `upsert` and
`delete_missing` where other rows refer to it, `replace_rows` where none do. Rows that are the same must not
be written, or a build without changes would bloat every table. Parents go before children, deletions
the other way round.

It runs as a role with `SELECT`, `INSERT`, `UPDATE` and `DELETE` only: no `TRUNCATE`, no DDL but temporary
tables, and maintenance only where `owns` says so. Settings are `SET LOCAL`, since PgBouncer pools by
transaction. `lock` takes `SHARE ROW EXCLUSIVE` on `catalog.build_state` before the snapshot is taken: a second build
waits, and reads what the first one committed.

`catalog.changes` says whether a build is due. Statement triggers (`catalog.note_change`) write it, one row
per transaction and origin. **A build that reads another source table needs the trigger on it**, in a migration;
`tests/db/test_catalog_incremental.py` runs a build that may read the watched tables only, so it fails when one
is forgotten. **Raise `RULES_VERSION`** (`app/build_catalog.py`) with every change that gives another catalog
for the same data: rules, normalization, stored columns, search text. It makes a build due and stops the
search vectors from being reused. A migration that adds a catalog column needs it too.

`tests/db/test_catalog_incremental.py` also compares the catalog after random changes with one built from
nothing. The dates in `added_at` come from `task_entities`; a build keeps a stored one if that is gone.

## Tasks and provenance

`ops.tasks` is the job record of every source: `source`, `kind`, `target`, and a `params` JSONB
holding everything kind-specific. A CHECK allows the pairs in `TASK_KINDS` (`uyecat/domain/models.py`), so a
new kind needs both and a migration. `parent_id` links deepening to its child artist scrapes.

The lifecycle (`uyecat/app/tasks.py`) works on the narrow `TaskUnitOfWork` port, so every unit of work has
`tasks`. `TaskRun` holds the counters of a Discogs or Bandcamp attempt: stage them, then
`run.commit(uow)` writes them with the data. Never report the working counters, only the task's.
`catalog build` writes its task in transactions of its own, or a failed build would leave no trace.
Outside Spotify an unexpected exception is stored by type only (`describe_safely`): its text may
quote stored Discogs content. The engine's `hide_parameters` and the Discogs schemas'
`hide_input_in_errors` keep values out of logged SQL and validation errors, though the detail
Postgres itself adds to an error can still name a row. `task resume` picks the context by `source`; `--force` restarts a
listing once per task (the `listing_restarted` counter), not once per attempt. Queries for
`deepen` and `library status` filter on `source = 'spotify'`, since kinds are shared.

Each source schema has a `task_entities`. It records which task saw which entity, with a `role` (`target` / `member` /
`discovered`) and `added_at` where the provider supplies it. `member` is what replaces a
`saved_tracks` table. Roles only ever get more specific, so link ordering cannot demote one.

**It accumulates and is never rewritten**:
writes are `ON CONFLICT … DO UPDATE SET last_seen_at` only, it takes no part in the
delete-then-insert used for child collections, and the only removal is the cascade from deleting
the task. This rule is the point of the feature — see the docstring on `TaskEntityRow`.

Provenance is applied by `TaskScopedCatalogRepository` (`app/task_scope.py`), a decorator
over the `CatalogRepository` port. `SqlAlchemyUnitOfWork` wraps the repository in it whenever the
factory is given a `task_id`, so any use case that calls `upsert_*` gets provenance without knowing
the decorator exists — that is how future task kinds inherit it for free. Delegation is spelled
out method by method rather than proxied, so mypy catches a port method the decorator forgot.
`app/source_task_scope.py` does the same for Discogs and Bandcamp; the catalog links nothing.

Migrations are hand-checked after autogeneration: Alembic does not emit `DROP TYPE` for enums, so
the initial migration drops them explicitly in `downgrade()` via its `ENUM_TYPES` tuple. `tests/db/test_migrations.py` runs
`alembic check` to catch model/migration drift. It does not see views: change one in a new migration
and test its rows (`tests/db/test_catalog_views.py`). A new schema must be added to
`MANAGED_SCHEMAS` in `migrations/env.py`. `db downgrade` below `ab1200000026` drops the user's
own data (schema `curation`), below `ab1200000009` the match
decisions, below `ab1200000023` the job queue; only `db reset` carries the decisions across, and the
scan settings. Below `ab1200000011` it refuses while other sources
have tasks, and below `ab1200000016` while `bandcamp artist|label` tasks exist; `db reset` lifts both
through `Config.attributes`, which no command line can set.
