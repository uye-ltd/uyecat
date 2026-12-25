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

## One-time setup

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
token is stored when Spotify sends one. If the refresh token itself stops working, `auth login`
again.

A refresh token can be spent once, so a process that renews holds the row (`SELECT … FOR UPDATE`,
`TokenStore.renew`) until the answer is stored. Another process that finds the same token expired
waits, and then uses the new one. A login removed meanwhile stays removed.

The row holds the tokens in plain text, in a database on your own machine — the same trust level as
the `.env` beside it. `db reset` deliberately carries it across: resetting scraped data is not the
same as unlinking your account. Use `auth logout` for that.
