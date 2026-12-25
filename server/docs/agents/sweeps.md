# Deepening and its estimate

Stopping, budgets, quotas and resuming are described in the
[library guide](../../packages/uyecat/AGENTS.md#incremental-sweeps-and-stopping). This is the
application's side, in `src/uyemanager/`.

`DeepenUseCase` (`app/deepen.py`) counts and pages artists with SQL queries over `task_entities` joined to credit
position. A fixed stale cutoff and upper artist id bound keep each attempt bounded while allowing
deepening to run days later, from any source, in slices. Tasks with a `parent_id` are not sources:
an artist seen only while deepening another is never owed, or every run would add to the queue.

The size of an artist comes from `catalog_shape()` — `artist_albums` of the artists walked, in the
release groups asked for — never from a constant: the one that used to be there made a weeks-long run
look trivial. `requests_per_artist` (`app/queries.py`) prices it: the artist, one or more pages per
group, the albums (batches of 20, or one by one without `UYECAT_ALLOW_DEPRECATED`), and the per-track
reads if asked for. When nothing has been walked in those groups the estimate is `None` and the CLI
prints a dash.

`DeepenRequest.fetch_full_tracks` defaults to **False** where `ScrapeRequest` defaults to
True: the per-track read buys only ISRC and popularity and costs five times the rest of an
album. See [the Spotify API notes](../spotify_api.md) for the measurements behind both.
