# Published tracks

The schema `published` is what other projects read: the recordings of the
[catalog](catalog.md#tracks) with their releases, tags and labels, and a search over them. It
needs PostgreSQL 17 or later.

It holds Spotify and Bandcamp data only, so unlike the rest of the catalog it may be displayed.

## The contract

- Changes only add: a column, a view or a function may appear, none is renamed, removed or given
  another meaning. So select columns by name, never `*`.
- Any other schema of this database may change at any time. Do not read it.
- Reading never waits for `catalog build`. Until the build commits, everyone sees the previous
  state; afterwards all views change at once.
- Read what belongs together in one statement, or in one `REPEATABLE READ` transaction: a build may
  commit between two statements.

## Views

`tracks`, one row per recording, however many source tracks and releases it has:

| Column | |
|---|---|
| `track_id` | Valid until the next build. [Do not store it](#storing-a-reference) |
| `source`, `source_key` | The source track that represents the recording: `spotify` before `bandcamp` |
| `title`, `artists`, `duration_ms`, `explicit` | As that track has them. `duration_ms` is NULL when unknown, `explicit` always is for Bandcamp |
| `isrc` | Of any of its source tracks, in the 12 character form |
| `year` | Of the earliest release that lists it |
| `release_source`, `release_key` | Its own release: rather not a compilation, then the earliest. NULL when no release is known |
| `release_title`, `label`, `cover_url` | Of that release |
| `tags`, `label_keys` | Keys of `facets`. The genres of its artists on Spotify and the tags of its releases on Bandcamp; the labels of all its releases |
| `search` | For `search_query`. The title weighs most, then the artists, then the release |

`releases`, one row per Spotify album or Bandcamp release:

| Column | |
|---|---|
| `source`, `source_key` | The key: an album id, or `album:ID` and `track:ID` on Bandcamp |
| `group_id`, `is_main` | Copies and editions of one album share `group_id`, and `is_main` marks one of them. The id is as short-lived as `track_id` |
| `title`, `artists`, `type` | `type` is `album`, `ep`, `single`, `compilation` or `unknown` |
| `released`, `year` | `released` as the source writes it: `1999`, `1999-05` or a full date |
| `label`, `label_key` | Both NULL when there is no label but the artist |
| `cover_url`, `url` | The cover and the page of the release |
| `track_count`, `total_tracks` | How many tracks are stored, and how many the source says it has |
| `duration_ms` | Of the stored tracks together; NULL when that of one is unknown |
| `tags`, `search` | As for tracks, with the genres of the release artists; the title weighs most, then the artists |

`release_tracks` (`source`, `release_key`, `position`, `disc_number`, `track_number`, `track_key`,
`track_id`) lists the tracks of a release. `release_key` is `releases.source_key`, `position` counts
from 1 over all discs, `track_key` is the source track listed.

`track_keys` (`source`, `source_key`, `track_id`) has the recording of every source track, not only
of those that `tracks` shows.

`facets` (`kind`, `key`, `name`, `tracks`) lists the values to filter by. `kind` is `tag` or `label`,
`name` is the usual spelling, `tracks` how many recordings have it.

## Search

`published.search_query(text)` turns whatever a user typed into a query. Every word counts as the
beginning of a word and all of them must be found, so it works from the first letters on. Case,
accents and punctuation do not matter: `bjork` finds "Björk", `ac/dc` and `dc` find "AC/DC". Text
without a letter or a digit gives an empty query, which finds nothing. Typing errors are not
forgiven.

```sql
select t.track_id, t.title, t.artists, t.release_title, t.cover_url
from published.tracks t, published.search_query('burial unt') q
where t.search @@ q and t.year between 2005 and 2010 and t.tags && array['dubstep']
order by ts_rank(t.search, q) desc, t.track_id
limit 50;
```

`published.fold(text)` is the form tag keys have, to look a typed tag up. `published.search_words(text)`
is the step both the index and the query go through; there is no need to call it.

## Storing a reference

Store `source` and `source_key`, with a copy of what you display. Do not store `track_id`: when two
recordings turn out to be one, an id retires, and after `db reset` the ids start again, so an old
one may mean another track.

To resolve a reference, look it up in `track_keys`. Any source track works there, whether or not it
still represents its recording:

```sql
select t.track_id, t.title, t.artists
from published.track_keys k join published.tracks t using (track_id)
where k.source = 'spotify' and k.source_key = '4uLU6hMCjMI75M1A2tKUQC';
```

If it is not there, try the ISRC of your copy, and otherwise show the copy as unresolved. To see
whether two references mean the same recording, compare the `track_id` they resolve to now, not the
keys.

A key is a Spotify track id, or `track:ID` on Bandcamp. A Bandcamp track without an id has
`album:ID:SEQUENCE`, which changes its meaning when the list of the album does.

## What to expect of the data

- **Incomplete releases.** Compare `track_count` with `total_tracks` before using a whole release. In
  December 2026 one album in six had fewer tracks stored than it has.
- **Repeats.** A release may list a recording twice, and more tracks than it declares, because Spotify
  substitutes tracks per market. Expect one `track_id` at two positions.
- **Split recordings.** Copies are joined only when that is certain, so some recordings are here more
  than once. A remaster is a recording of its own unless the ISRC says otherwise.

## Access

A reader needs `CONNECT` on the database, `USAGE` on the schema and `SELECT` on the views, and no
right on any other schema. Migration `ab1200000021` grants this to the role `uyecast_app`, including
the views added later. The role must exist by then, so the order is:

1. Create the database and its owner, then the role `uyecast_app`.
2. Run `uyecat db upgrade` as the owner. Default privileges cover only what that same role creates later.
3. Run `uyecat catalog build` as the owner, or as a role with the
   [rights it needs](catalog.md#rights); until then the views are empty.

A server without the role is no error: the migration grants nothing and goes on. So check:

```sql
select has_schema_privilege('uyecast_app', 'published', 'USAGE') as schema_usage,
       has_table_privilege('uyecast_app', 'published.tracks', 'SELECT') as views;
```

If the role was created too late, both are false. Apply the last revision again, which touches no
data (if later revisions exist, this undoes them too, so run the grants of the migration by hand):

```bash
uyecat db downgrade ab1200000020
uyecat db upgrade
```
