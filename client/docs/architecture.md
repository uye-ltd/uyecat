# Architecture

Feature-Sliced Design: `app` > `pages` > `widgets` > `features` > `entities` > `shared`. A layer imports only the layers below it, through their public API; ESLint (`boundaries`) and Steiger enforce it. There are no widgets yet.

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
