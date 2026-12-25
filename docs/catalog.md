# Catalog

Spotify, Discogs and Bandcamp each keep their own schema. `catalog build` reads all three and
writes the schema `catalog`: one entry per artist, label, release group (an album as a work) and
release (one edition), linked to the records of each source. It works offline and never changes a
source. The tables and views are described in the [data model](data_model.md#catalog-schema-catalog).

## Workflow

1. **Collect**: `scrape artist`, `library …`, `discogs artist|label`,
   `bandcamp account|artist|label`. Any order, any time.
2. **Build**: `catalog build`. It prints counters only.
3. **Review**: `catalog review` lists matches that were suggested but not made.
4. **Decide**: `catalog link` or `catalog reject`, with the command the review prints.
5. **Build again**: decisions take effect only then.

```bash
uyecat catalog build
uyecat catalog review --kind artist --limit 50
uyecat catalog link artist spotify:0uCCBpmg6MrPb1KY2msceF discogs:413854
uyecat catalog reject label 'spotify:northern lights' discogs:1234
uyecat catalog build
```

Start with artists: a linked artist lets the next build link its releases by title and year, so
many group suggestions settle themselves.

Building is safe to repeat. Unchanged data and decisions give the same catalog with the same ids.
It is one transaction: if it fails or is interrupted, the previous catalog stays. Every build is in the
task history, the failed ones too: `task list --source catalog`. A build is not resumed; run it again.

## How matches are made

A wrong match is worse than a missed one. Whatever is ambiguous, contradicted or supported by a
name alone becomes a *pending* suggestion, which joins nothing.

| Method | Links | Condition |
|---|---|---|
| `barcode` | groups, editions | The same normalized barcode and agreeing titles. A code that points at several Discogs works, or at several editions of one, is pending |
| `shared_release` | artists, labels | Compatible names that meet on a linked group |
| `shared_titles` | artists | The same name and at least two distinctive titles with compatible years |
| `artist_title_year` | groups | A linked artist, the same title and version, and a compatible year and type |
| `name` | artists, labels | Never linked: always pending |
| `decision` | anything | You said so |

- Artists and groups are matched in rounds, because each helps the other, until nothing changes.
- Two ids of one provider are different on purpose: two Discogs artists, or two Discogs works,
  are joined only by your decision. Spotify does have copies of one album, and those are joined.
- Versions count: a live album, a remix release or "Volume 2" is not the plain title.
- Discogs writes a parallel title as `Original = Translation`. The whole title matches like any
  other. A release of a linked artist titled like one part only, with the same version and a type
  that does not contradict, is suggested as *pending* and never linked, whatever the years.
- A Discogs master is a group, and its releases are the editions of it. A release without a
  master is a group of its own.
- "Various", "Not On Label" and similar are not entities. The credit keeps its text.

Where sources disagree, labels, catalogue numbers and titles come from Discogs first, then
Spotify, then Bandcamp; artist names from Spotify first. The year of a group is the earliest known.

## Tracks

The build also finds the recordings behind the tracks of Spotify and Bandcamp, so that a track on a
single, an album and three compilations is there once. Other projects read them through the schema
[`published`](published.md).

Only tracks whose first credited artist is the same catalog artist are compared. Rules, the
strongest first:

| Method | Condition |
|---|---|
| `isrc` | The same code, agreeing titles, and durations at most 10 seconds apart |
| `artist_title_duration`, within Spotify | The same title, version, re-edition mark, explicit flag and duration to the millisecond |
| `artist_title_duration`, Bandcamp to Spotify | A distinctive title, the same version and re-edition mark, and exactly one recording within 2 seconds, since Bandcamp states whole seconds |

- A recording never has two ISRCs. Copies without a code that fit two coded recordings are joined to
  each other and to neither of those.
- A track without a duration, or credited to "Various Artists" and the like, is joined by ISRC only.
- Durations must be equal because a small difference is not a small doubt: of tracks alike in all
  else but up to a second apart, only about half share an ISRC. A remaster is a recording of its own.
- There are no pending suggestions and no decisions about tracks.
- What is displayed comes from the source tracks and releases themselves, never from the other tables
  of the catalog, whose titles may come from Discogs. Discogs tracks take no part.

## Decisions

`link` and `reject` store one decision about one pair, in either order. Repeating it changes
nothing, the opposite command replaces it, and `catalog undecide <kind> <a> <b>` forgets it.
Decisions name source keys, not catalog ids, so they survive rebuilds and `db reset`.

A key is `source:key`, and only the first colon separates. Quote a key with spaces.

| Kind | Spotify | Discogs | Bandcamp |
|---|---|---|---|
| `artist` | `spotify:ID` | `discogs:ID` | `bandcamp:ACCOUNT_ID:name` |
| `label` | `spotify:label text` | `discogs:ID` | `bandcamp:account:ID`, `bandcamp:name:label text` |
| `group` | `spotify:ALBUM_ID` | `discogs:master:ID`, or `discogs:release:ID` without a master | `bandcamp:album:ID`, `bandcamp:track:ID` |
| `release` | `spotify:ALBUM_ID` | `discogs:ID` | `bandcamp:album:ID`, `bandcamp:track:ID` |

Names in keys are normalized ("Warp Records" is `warp`), and you may type either form. A
malformed key, or one that nothing collected has, is an error with exit code 1, and nothing is
stored.

- A rejection forbids the two from sharing an entry even through a third record.
- Confirming two releases also joins their groups.
- The build reports `decision_conflicts` (a confirmation contradicted by a rejection, which wins)
  and `decisions_unmatched` (an entity that is not in the catalog now, such as a Discogs artist
  known from technical credits only). Both stay stored.

## Why Discogs names are not shown

The Discogs API terms forbid showing data that lags the site by more than six hours. This project
stores Discogs data and does not display it. The review prints the Discogs id, the method, the
confidence and a link to the page, next to the Spotify or Bandcamp name; open the link to
compare. For the same reason there is no command that prints a catalog entry: the discography
views are for queries inside the database, and nothing in `public` reads them.

## Known limits

- **Few barcodes on small labels.** Many vinyl and self-released editions have none. They depend
  on artist, title and year, so expect more suggestions there.
- **Only fetched releases count.** A release known from a listing alone has no credits or barcode
  and enters the catalog once it is fetched.
- **Very common names** give at most 10 name suggestions per artist or label.
- **Readers wait during the final write.** The tables are emptied with `TRUNCATE`, so from then
  until the commit any query on them waits. The build in turn waits up to 60 seconds for open
  reads, then gives up and leaves the old catalog. Only one build runs at a time.
  Track tables are not concerned: only their changed rows are written, and their readers never wait.
- **Memory** grows with the number of releases: titles, names, years and barcodes are held in
  memory while matching. Tracks are read and matched one artist at a time.
- **The first build with tracks is slow**, because every track is written and indexed. Later ones write
  only what changed.
- **Ids can retire.** When two entries merge, one id survives and the other is never reused. After
  `db reset` ids start again from 1. Keep a source key where a lasting reference is needed.
