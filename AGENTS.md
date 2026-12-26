# uyecat

Collects music catalogs into a local PostgreSQL database: Spotify (artists, releases, tracks,
credits, your library), Discogs (artists and labels) and Bandcamp (accounts and releases).
`catalog build` links the same artists, labels and releases across the sources.

- Check Git status before editing and preserve existing changes.

## Layout

| Path | Contents |
| --- | --- |
| `server/` | `uyemanager`: database, migrations, catalog build, HTTP API, the `uyecat` command; the uv workspace |
| `server/packages/uyecat/` | `uyecat`: the library that reads and parses the sources |
| `server/docs/` | Data model, catalog, published views, the sources, guides of the application |
| `client/` | The web interface (React), its guides in `client/docs/` |
| `docs/agents/` | Guides for the repository as a whole |
| `client/openapi/` | Schema of the HTTP API, written by `uv run poe openapi` in `server/`; never by hand |
| `compose.yaml` | `postgres`, `migrate`, `app`, `server`, `client`, `worker` |
| `compose.dev.yaml` | The API and the client with hot reload, with a database of its own |
| `compose.auth.yaml` | A full login behind uye-gate, with a database of its own |

## Where to find instructions

Before editing, read every guide that applies.

- Work in `server/`, including tests → [application](server/AGENTS.md).
- Work in `client/` → [web client](client/AGENTS.md).
- Work in `server/packages/uyecat/` → [library](server/packages/uyecat/AGENTS.md).
- Work on the Compose file, env files, hooks or CI → [local development](docs/agents/local-dev.md).
- Change the schema `published`, which other projects read →
  [Published tracks](server/docs/published.md). Other repositories link to
  [docs/published.md](docs/published.md): keep that pointer.

## Commands

```bash
(cd server && uv sync --all-groups)
(cd server && uv run poe check)          # the gate
(cd server && uv run uyecat --help)
(cd client && pnpm install --frozen-lockfile)
(cd client && pnpm check)          # the gate of the client
docker compose run --rm app show stats   # from the root
(cd client && pnpm exec lefthook install)  # Git hooks, see local development
```

## Invariants

- The library imports neither the application nor a database or a CLI; dependencies inside each
  package point inwards.
- Stored Discogs data is shown only by the private web interface and its API, always with the date
  it was fetched. It never reaches `published`, `public` or the command line
  ([Catalog](server/AGENTS.md#catalog)).
- The schema `published` is a contract with other projects: only add to it.
- The local database and `catalog.match_decisions` are the user's data. Never recreate the
  `postgres` container or its volume, and never print or change either `.env` file.
- The repository is public: no private data, server addresses or credentials.
- Do not lower coverage thresholds, disable checks, relax import contracts or add suppressions only
  to pass CI.
- Code, docs, comments and commit messages are in English.

## Commits

Conventional Commits, with an English subject line. Leave creating, amending and pushing commits to
the user unless asked.
