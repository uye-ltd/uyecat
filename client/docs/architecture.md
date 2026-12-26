# Architecture

Feature-Sliced Design: `app` > `pages` > `widgets` > `features` > `entities` > `shared`. A layer imports only the layers below it, through their public API; ESLint (`boundaries`) and Steiger enforce it. `shared/lib/navigation` gives the layers below `pages` a link, `AppLink`, which `app` draws with the router.

Entities define repository ports; HTTP adapters implement them over the client generated from `openapi/openapi.json`. `app/composition` binds them and tests replace them.

## Sections

A section appears in the navigation once its page exists. The names and order are those of the chosen design:

| Group | Section             | Path          | Phone |
| ----- | ------------------- | ------------- | ----- |
| 1     | Dashboard           | `/`           | key   |
| 1     | Search              | `/search`     | key   |
| 1     | Artists             | `/artists`    | More  |
| 1     | Labels              | `/labels`     | More  |
| 1     | Releases            | `/releases`   | More  |
| 1     | Tracks              | `/tracks`     | More  |
| 1     | My library          | `/library`    | key   |
| 2     | Queue               | `/jobs`       | key   |
| 2     | Matches             | `/matches`    | More  |
| 2     | Tags and favourites | `/marked`     | More  |
| 2     | Statistics          | `/statistics` | More  |
| 2     | Settings            | `/settings`   | More  |

A phone has one row of keys; `ON_PHONE` in `app/layouts/app-shell.tsx` says which sections have one, and the rest are in the sheet behind "More".

## Matches

- The queue of suggestions is read once for each catalog build and kept still while it is worked through; what has been decided or skipped is left out by the page. The sides of the next pair are read ahead.
- S, D, N and U (same, different, skip, undo) act only while no field, list or dialog has the focus, and ignore a held key.

## Your own data

- Favourite, hidden, tags and a note belong to artists, labels, releases as works and tracks (`entities/curation`); `widgets/own-data` puts the controls under the name of each.
- A note is saved only when asked. What is typed and not saved is kept in the tab's session storage.
- Lists take `tag`, `favourite` and `hidden` in their address. Hidden entries are listed only alone.

## Collection screens

- What a list shows (search, filters, order) is in its address; pages of a list are cached for half an hour, so going back returns to the same place.
- Catalog ids can retire when the catalog is rebuilt. The page of an entry keeps the key of one of its source records in the address (`?key=`) and follows it with `/records/entry`; without one it says so and offers search.
- A job offered by a page opens `/jobs/new` with the prefill of the API in the address: it is previewed at once and started only by the user. A source the prefill names is not searched by name again.
- A release is one page with every edition of it; `/tracks/:id` is one recording. My library keeps the chosen list in `?view=`, and a playlist is at `/library/playlists/:id`. What has left the library is shown apart.
- A wrong link between records is taken back on the release page: a `reject` decision about the pair that made it, which the next catalog build applies. A record the entry started from has no pair.
- The answer of a source is read only when asked for (`/records`).
- Discogs data is shown with the date it was fetched, and its names stay out of document titles.
- `/` reaches the search field of the page or the search page; Ctrl or Cmd+K the search page.

## Spotify login

`main.tsx` takes `code` and `state` out of the address of `/spotify/callback` before anything else runs
(`takeSpotifyReturn`), so they reach neither the history nor a log nor the sign-in link. The page hands
them to the API once. A login can be started only where the client is open at the origin of the return
address the server names.

## Session

| `GET /api/v1/me` | Shown                                  |
| ---------------- | -------------------------------------- |
| 200              | The page                               |
| 401              | Sign-in screen, to `/auth/login?next=` |
| 403              | No-access screen                       |

A 401 or `editor_required` of any later request reads the session again.

## Errors and polling

Errors are RFC 9457 problems. `shared/api/errors.ts` is the one place that reads them: `ApiError`, the code, `retry_at`, and the words shown. A problem with `retry_at` is not retried at once.

`/overview` says in `poll_after_seconds` when to ask again; `pollAfter` follows it. TanStack Query pauses polling while the tab is hidden.

## Outside hosts

The CSP allows images from `i.scdn.co`, `f4.bcbits.com` and `i.discogs.com`, and nothing else outside the page origin. The Spotify Web Playback SDK of the player will need exceptions for its script, frame and connections.
