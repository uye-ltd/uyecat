# entities layer

Domain types, a repository port, its HTTP adapter and query options.

- `model/`: types, the `<Entity>Repository` port with its context provider and hook, query keys and options. The wire models of the generated client are the domain types while nothing needs another shape.
- `api/`: `createHttp<Entity>Repository(client)`, the only code that calls the SDK.
- `session` reads `/api/v1/me`: 401 is a signed-out visitor, 403 an account without the role.
- `overview` reads `/api/v1/overview` again after `poll_after_seconds`, not while the tab is hidden. A mutation that changes jobs or the build invalidates `overviewQueries`.
- `job` holds goals, previews, jobs and their words; what is unfinished is polled while the queue or a job is open.
- `collection` reads artists, labels, releases, tracks, the stored answers of the sources, search and the size of what is stored.
- `library` reads the Spotify library and its playlists.
- `spotify` holds the login to Spotify and takes what Spotify sends back out of the address.
- `playback` is the player: the Web Playback SDK, the token it takes from the server and the keys
  that start it.
- `scan-setting` reads and changes what the worker goes by.
- `match` reads, makes and forgets the decisions about which records are the same.
- May import only shared, and other entities only through `@x`.
