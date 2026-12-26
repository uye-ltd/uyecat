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

## Player

Spotify plays in the browser through its Web Playback SDK (`entities/playback`, brought over from
uyepress and reduced); `widgets/player-bar` is the bar at the foot of the frame.

- One `Player` lives in the dependencies of the application, so it outlasts every change of page. The
  SDK script, and with it the connection to Spotify, is loaded at the first play only.
- The token comes from `POST /api/v1/spotify/player-token` and is kept in memory until shortly before
  it runs out ([server](../../server/docs/auth.md#the-player)). The browser starts playback itself
  with `PUT api.spotify.com/v1/me/player/play`, one request for each start, as uyepress does: the
  device is the browser's, and the server would only relay. Pause, seek, previous, next and volume go
  to the SDK, and its events say what plays; nothing is polled.
- A request plays an album, playlist or artist of Spotify (`context`) or a list of tracks (`uris`),
  and Spotify goes through it by itself. The saved tracks have no list to name, so up to 100 are sent
  from the one pressed. Shuffle and repeat are left as the user has them.
- The track in the bar links to its page where the list it came from knows one, else to that list.
- What Spotify does not have is not embedded: a release or track of Bandcamp links to its page.
- While the page has the focus, not a field, a key or a list, Space pauses and goes on and the left
  and right arrows seek by 10 seconds. Not on `/matches`, which has keys of its own.
- Every problem is said in the bar with a link to the same thing in Spotify, and to Settings when a
  new login helps. A browser the SDK does not work in, a phone included, is such a problem.
- To play, the user needs Spotify Premium, and a login made with the player's scopes: one made
  before has to be repeated on the Settings page, once.

## Outside hosts

The CSP allows images from `i.scdn.co`, `f4.bcbits.com` and `i.discogs.com`, and for the player the
script and the frame of `sdk.scdn.co` and requests to `api.spotify.com`. Audio stays inside the
frame, which has a policy of its own, so no `media-src` is opened. It is one policy for every page,
since the player starts on any of them without a reload. `vite preview` sends the same headers from
the same snippet; `pnpm dev` sends none. In mock mode the worker stands in for the SDK and the player
API.
