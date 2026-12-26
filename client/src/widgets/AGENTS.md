# widgets layer

One slice per block that more than one page shows (`widgets/<name>/`, exported from `index.ts`).

- `entry-list`: the matrix of artists or labels with its search, filters and order; its `search` is what the address holds, read by `parseEntrySearch`.
- `entry-record`: the page of an artist or label around what only its kind has: header, completeness with the jobs that load the rest, and the way on from a retired id.
- `player-bar`: what plays, its controls and keys, and what is in the way.
- `release-list`: releases, of an artist, a label or the whole catalog, a page at a time.
- `library-tracks`: saved tracks, or those of a playlist.
- Routing is out of reach: link with `AppLink` of `shared/lib/navigation`, take navigation as callbacks.
- May import features, entities and shared, not other widgets.
