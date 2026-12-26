# uyecat

Collect music catalogs into a local PostgreSQL database: Spotify (artists, releases, tracks,
credits, your library), Discogs (artists and labels) and Bandcamp (accounts and releases).
`catalog build` links the same artists, labels and releases across the sources.
`uyecat serve` is an HTTP API over the job queue, and `client/` is its web interface.

> Catalog data comes from the **Spotify Web API**. Content is © Spotify and its licensors; attribute
> it to Spotify wherever you surface it, and do not use it to train machine learning models. See the
> [Spotify Developer Terms](https://developer.spotify.com/terms).

| Directory | Contents |
| --- | --- |
| [client/](client/) | The web interface |
| [server/](server/) | `uyemanager`: database, migrations, catalog build and the `uyecat` command |
| [server/packages/uyecat/](server/packages/uyecat/) | `uyecat`: the library that reads and parses the sources; no database |

## Quick start

1. Create an app on the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) with
   the **Web API** and the redirect URI `http://127.0.0.1:8888/callback`.
2. Configure. `discogs` commands also need `UYECAT_DISCOGS_TOKEN`
   ([personal access token](https://www.discogs.com/settings/developers)).

   ```bash
   cp server/.env.example server/.env    # fill in UYECAT_CLIENT_ID and UYECAT_CLIENT_SECRET
   ```

3. Run in containers, from the repository root. Postgres and the migrations are started first:

   ```bash
   docker compose run --rm app scrape artist 4Z8W4fKeB5YxbusRsdQVPb
   docker compose run --rm app show stats
   ```

   Or run the CLI on the host, from `server/`, with the database in a container
   (Python 3.14 and [uv](https://docs.astral.sh/uv/)):

   ```bash
   cd server
   uv sync --all-groups
   uv run poe up                              # Postgres alone
   uv run uyecat db upgrade
   uv run uyecat scrape artist "Radiohead"
   ```

The `library` commands read your own Spotify library and need a login first, see
[Authorization](server/docs/auth.md).

The CLI and the app containers read `server/.env`; compose fills the `postgres` service from the
`.env` in the repository root. Both are git-ignored.

## Web interface

```bash
docker compose -f compose.dev.yaml up --build   # http://127.0.0.1:8041
```

It has a database of its own and runs the API too. See [the client](client/docs/getting-started.md)
for running it on the host, the built images and a full login.

## HTTP API

`uyecat serve`, on http://127.0.0.1:8040 (`/docs` outside production). See [HTTP API](server/docs/api.md) for running it on the host, login,
errors and the schema.

## Documentation

- [Commands](server/README.md#commands) and [Getting started](server/docs/getting_started.md)
- [Data model](server/docs/data_model.md), [Catalog](server/docs/catalog.md) and
  [Published tracks](server/docs/published.md), which other projects read
- Sources: [Spotify](server/docs/spotify_api.md), [Discogs](server/docs/discogs_api.md),
  [Bandcamp](server/docs/bandcamp.md)
- Settings: [server/.env.example](server/.env.example) documents every variable
- Working on the code: [AGENTS.md](AGENTS.md)

## Development

```bash
cd server
uv run poe check    # format, lint, import contracts, types and tests
cd ../client && pnpm check
```

Database tests start a throwaway Postgres container, so Docker must be running. Git hooks, CI and
the Compose files: [local development](docs/agents/local-dev.md).

## License

MIT — see [LICENSE](LICENSE).
