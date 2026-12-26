# Local development

## Services

`compose.yaml` in the root has `postgres` (Postgres 17 on 127.0.0.1:5432, volume `uyecat_pgdata`),
the one-shot `migrate` and `app` services, and `worker`, which runs the [job queue](../../server/docs/jobs.md).
All but the first are the image `uyecat:local` built from `server/`.
The same image serves the [API](../../server/docs/api.md) as the service `server` (no published port),
and `client` is the [web interface](../../client/docs/getting-started.md) on 127.0.0.1:8042. Both start
with `docker compose up`; the API lets nobody in without Keycloak settings in `server/.env`, or
`UYECAT_API_ENVIRONMENT=development` and `UYECAT_API_DEV_USER=demo` in the shell.

`compose.dev.yaml` is apart from it: project `uyecat-dev` with a Postgres 18 of its own that publishes
no port, the API with hot reload on 127.0.0.1:8040 and a demo user, the Vite server on 127.0.0.1:8041,
and the worker behind the profile `worker`. It takes the keys of the sources from `server/.env`, so
scans and previews there spend the shared quota. `down -v` removes its database. Run it from the root,
and only with `-f compose.dev.yaml`.

`compose.auth.yaml` is a third project, `uyecat-auth`, with a database of its own: the built images
behind uye-gate and a stand-in edge on 127.0.0.1:8043. Run it alone, never merged with `compose.yaml`.

- The local database holds the user's collected data and another project reads it. Never recreate,
  upgrade or remove the `postgres` container or its volume without being asked. A new major of the
  image needs a dump and restore, so Dependabot ignores majors of it.
- `worker` is behind a profile, so that `docker compose up` does not spend the quota of the sources. Start it
  with `docker compose --profile worker up -d worker`. It gets a minute to stop: keep
  `UYECAT_WORKER_STOP_TIMEOUT` below `stop_grace_period`.
- Production runs Postgres 18 and so do the tests; `poe test-migrations-17` covers the local one.

## Env files

| File | Read by |
| --- | --- |
| `server/.env` | the CLI and `uyecat serve` started in `server/`; the containers of both Compose files (`env_file`) |
| `.env` (root) | compose, to fill `${...}` in `compose.yaml`: the `postgres` service and its published port |

- Run `docker compose` from the root. Started in `server/`, it finds `compose.yaml` above but fills
  `${...}` from `server/.env`, and a different value would recreate the database container. `poe up`
  and `poe down` pass `-f ../compose.yaml`, which makes it read the root `.env`.
- The database user, password, name, port and bind address must be the same in both files.
- Both files are untracked and hold credentials: never print or commit them.

## Hooks and CI

- `lefthook.yml` formats and lints staged files, type-checks the client, checks its layers and the
  server's lock file, scans for secrets and checks commit messages (commitlint, Conventional Commits).
  In `client/`: `mise install`, `pnpm install`, `pnpm exec lefthook install`.
- The Claude Code hooks in `.claude/` format and lint an edited server Python file, check an edited
  client file and, at Stop, run `poe quick` when server Python files changed; they do not replace
  `poe check` or `pnpm check`.
- `.github/workflows/server-ci.yml` runs on push and pull request to `main` and `dev` and on `workflow_call`,
  in three parallel jobs.
  `static`: format check, lint, import contracts, mypy, pip-audit. `test`: pytest, the library on its
  own, migrations on Postgres 17. `image`: `docker compose config` of both files, build of the server
  image, a smoke test of the API without a database, and two trivy scans (CRITICAL/HIGH) of the
  repository and the image.
- `.github/workflows/client-ci.yml` runs when `client/` changes: `check` (`pnpm check`, build, audit,
  E2E) and `image` (build, refusal of a bad API origin, E2E against the container, trivy).
- Database tests start a throwaway Postgres container via testcontainers, so they need Docker
  (present on `ubuntu-latest`). `UYECAT_TEST_DB_URL` reuses an existing database instead; `UYECAT_TEST_DB_IMAGE` picks the image.
- Dependabot opens weekly PRs for uv, npm, Docker, Compose and GitHub Actions (`.github/dependabot.yml`).
- There is no release workflow and nothing is published to PyPI. `CHANGELOG.md` is history only.
- Lint Dockerfiles with `hadolint`, workflows with `actionlint`.
