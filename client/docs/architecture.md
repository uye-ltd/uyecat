# Architecture

Feature-Sliced Design: `app` > `pages` > `widgets` > `features` > `entities` > `shared`. A layer imports only the layers below it, through their public API; ESLint (`boundaries`) and Steiger enforce it. `shared/lib/navigation` gives the layers below `pages` a link, `AppLink`, which `app` draws with the router.

Entities define repository ports; HTTP adapters implement them over the client generated from `openapi/openapi.json`. `app/composition` binds them and tests replace them.

## Sections

A section appears in the navigation once its page exists. The names and order are those of the chosen design:

| Group | Section    | Path        |
| ----- | ---------- | ----------- |
| 1     | Dashboard  | `/`         |
| 1     | Artists    | `/artists`  |
| 1     | Labels     | `/labels`   |
| 1     | Releases   | `/releases` |
| 1     | Tracks     | `/tracks`   |
| 1     | My library | `/library`  |
| 2     | Queue      | `/jobs`     |
| 2     | Matches    | `/matches`  |
| 2     | Settings   | `/settings` |

## Collection screens

- What a list shows (search, filters, order) is in its address; pages of a list are cached for half an hour, so going back returns to the same place.
- Catalog ids can retire when the catalog is rebuilt. The page of an entry keeps the key of one of its source records in the address (`?key=`) and follows it with `/records/entry`; without one it says so and offers search.
- A job offered by a page opens `/jobs/new` with the prefill of the API in the address: it is previewed at once and started only by the user. A source the prefill names is not searched by name again.
- A release is one page with every edition of it; `/tracks/:id` is one recording. My library keeps the chosen list in `?view=`, and a playlist is at `/library/playlists/:id`. What has left the library is shown apart.
- A wrong link between records is taken back on the release page: a `reject` decision about the pair that made it, which the next catalog build applies. A record the entry started from has no pair.
- The answer of a source is read only when asked for (`/records`).
- Discogs data is shown with the date it was fetched, and its names stay out of document titles.
- `/` reaches the search field of the page or the search page; Ctrl or Cmd+K the search page.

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
