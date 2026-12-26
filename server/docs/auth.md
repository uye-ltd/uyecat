# Authorization

Spotify has two authorizations, and the command you run decides which one.

| Commands | Flow | Needs a login? |
|---|---|---|
| `scrape *`, `search *` | Client Credentials (app-only) | No |
| `library *` | Authorization Code with **PKCE** | Yes, but for `library status` and `library deepen --dry-run` |
| `task resume` | That of the resumed task | For a `library` task |
| `show *`, `db *`, `backfill`, `catalog *`, `task list`, `task show` | None: they only use the database | No |
| `discogs *` | A Discogs token (`UYECAT_DISCOGS_TOKEN`), but for `backfill --source discogs` | No |
| `bandcamp *` | None | No |

The catalog is public, so scraping an artist needs nothing but the app's own credentials. Your
library is not, so those commands act on your behalf.

## Logging in from the web client

The web client offers the same login on its Settings page, and both write the same row, so either one
serves every command, the worker and the server.

1. The server makes a state and a PKCE verifier, keeps them in `ops.spotify_logins` for ten minutes,
   bound to the signed-in user of the API, and sends the browser to Spotify.
2. Spotify returns to the page `/spotify/callback` **of the client**, not to the API, so that the code
   is in no access log of the API. The client removes code and state from the address and the history
   before it loads anything else, and the nginx of its image neither logs that page nor sends it as a
   referrer. A proxy in front must not log its query either.
3. The page posts them to `POST /api/v1/spotify/callback`. The state is used up whatever follows, and
   the server trades the code for tokens. No route ever returns the refresh token or the verifier;
   one route returns the access token, [for the player](#the-player).

Set `UYECAT_CLIENT_ID` and `UYECAT_API_SPOTIFY_REDIRECT_URI`, and enter that address in the Developer
Dashboard exactly. It is never taken from the headers of a request.

| Where | Redirect URI |
| --- | --- |
| Production | `https://cat.uye.rocks/spotify/callback` |
| `compose.dev.yaml`, `pnpm dev` | `http://127.0.0.1:8041/spotify/callback` |
| The client of `compose.yaml` | `http://127.0.0.1:8042/spotify/callback` |

Open the client by the host of that address: locally `127.0.0.1`, never `localhost`, or the return
lands where you are not signed in.

The login asks for the scopes of the scans and of the player (`SCAN_SCOPES` and `PLAYER_SCOPES` in
`core/container.py`) and keeps what was granted before. A login that lacks a scope of the scans, or
whose renewal Spotify refused, shows in "Needs attention". The name shown is the display name Spotify
gave; no email is stored, although `user-read-email` is asked: the Web Playback SDK requires it.

Logging out deletes the row. A process that already holds an access token may use it until it expires,
at most an hour. To take the consent back, remove the app in the account settings of Spotify.

## The player

The web client plays music in the browser with Spotify's Web Playback SDK, which needs an access
token there. One login serves the scans and the player: `POST /api/v1/spotify/player-token` gives the
signed-in editor the access token of the stored login and when it runs out, and nothing else of it.
The token is renewed first when it has under five minutes left, under
[the same row lock](#where-the-token-lives) as the scans. The answer is `Cache-Control: no-store`
and the token is in no log. The browser keeps it in memory only.

This is the one place where a token leaves the server. The token allows all that the login allows,
reading the library included, for at most an hour; scripts of the page could read it, so the
Content-Security-Policy of the client admits no scripts but its own and Spotify's SDK.

The player needs Spotify Premium, and these scopes beyond the scans': `streaming`,
`user-read-email` and `user-read-private` for the SDK, `user-modify-playback-state` to start
playback. **A login made before the player lacks them**: scans go on with it, and the player asks to
log in again on the Settings page, once. A login of the command line does not ask for them unless
told to with `--scope`.

## One-time setup on the command line

The redirect URI must exist in the Developer Dashboard **exactly** as the CLI builds it:

```
http://127.0.0.1:8888/callback
```

Spotify rejects `localhost` and wildcards; `127.0.0.1` is the one loopback form it accepts. Change
the host or port with `UYECAT_REDIRECT_HOST` / `_PORT` and update the Dashboard to match.

## Logging in

```bash
uv run uyecat auth login --scope user-follow-read --scope user-library-read
uv run uyecat auth status
uv run uyecat auth logout
```

`auth login` opens your browser, catches the redirect on a one-shot local server, checks the
`state` it sent, and exchanges the code using the PKCE verifier. **The client secret is never part
of this exchange** — PKCE does not need one.

Run it on your own machine: it needs a browser and a port to listen on. `--no-browser` prints the
URL instead of opening it.

## Scopes are requested on demand

Nothing is requested preemptively. Each command declares the least it needs:

| Command | Scopes |
|---|---|
| `library followed` | `user-follow-read` |
| `library saved-tracks`, `library saved-albums` | `user-library-read` |
| `library playlists` | `playlist-read-private`, `playlist-read-collaborative` |
| `library playlists --owned-only` | the above plus `user-read-private` |
| `library playlist <ref>` | `playlist-read-private` |
| `library deepen` | any login will do |

If there is no login, or it is missing a scope, the command stops **before making any API call** and prints the
command that fixes it:

```
missing scope(s) user-follow-read; run `uyecat auth login --scope user-follow-read`
```

No task row is written in that case, and `task resume` leaves the task as it was — a missing consent
is not a failed scrape. `--scope` adds to
what you already granted, so you never lose scopes by logging in again.

## Where the token lives

In the `oauth_tokens` table of the same Postgres you scrape into. That is why a container needs no
volume or environment plumbing to use your login: it reads the same row.

The access token is refreshed automatically, 30 seconds before it expires, and a rotated refresh
token is stored when Spotify sends one. If the refresh token itself stops working, log in again; the refusal
is noted in `renewal_failed_at` until a renewal works.

A refresh token can be spent once, so a process that renews holds the row (`SELECT … FOR UPDATE`,
`TokenStore.renew`) until the answer is stored. Another process that finds the same token expired
waits, and then uses the new one. A login removed meanwhile stays removed.

The row holds the tokens in plain text, in a database on your own machine — the same trust level as
the `.env` beside it. `db reset` deliberately carries it across: resetting scraped data is not the
same as unlinking your account. Use `auth logout` for that.
