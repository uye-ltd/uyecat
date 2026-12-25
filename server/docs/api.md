# HTTP API

`uyecat serve` (`src/uyemanager/api/`) is what the web client talks to: jobs, scan settings, the
state of the sources and of the catalog build. It runs no scans itself; the
[worker](jobs.md#the-worker) does.

```bash
uv run uyecat serve            # http://127.0.0.1:8040, from server/, with the database of server/.env
docker compose -f compose.dev.yaml up --build    # from the root: a database of its own, hot reload
```

Routes are under `/api/v1`. `/live`, `/ready` and `/metrics` (Prometheus) need no login. Outside
production `/docs` shows every route with its models.

## Login

Every route under `/api/v1` needs a Keycloak access token (`Authorization: Bearer`) of the client
`uyecat`, with the audience `uyecat-api` and the role `editor`; on the server uye-gate adds it. Set
`UYECAT_KEYCLOAK_ISSUER` and `UYECAT_KEYCLOAK_INTERNAL_URL`.

For local development, `UYECAT_API_ENVIRONMENT=development` and `UYECAT_API_DEV_USER=demo` add
`/auth/login`, which signs that user in with a cookie and no password. The environment is
`production` unless set, and there the server refuses to start with a demo user.

The login of Spotify is another one, of the user of the sources: `GET /sources` says whether it is
there and what it lacks.

## Errors

Every error is an [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) problem
(`application/problem+json`) with `code` and `request_id`, which the log has too. `api/errors.py`
maps the errors.

| Status | `code` | Meaning |
| --- | --- | --- |
| 401, 403 | `login_required`, `editor_required`, `cross_site` | Who is calling |
| 404 | `not_found` | |
| 409 | `conflict` | The job is not in a state that allows this |
| 409 | `source_not_authorized` | A source has no login or token; `type` tells it apart |
| 422 | `invalid` | The request; `errors` names the fields |
| 503 | `source_quota` | A source refuses requests until `retry_at` |
| 503 | `source_unavailable`, `database_unavailable`, `identity_unavailable` | Try again later |

A preview asks several sources, so it answers 200 and says of each one why it could not, in
`problem.kind`: `login`, `quota` (with `retry_at`) or `error`.

## Polling

Poll `GET /api/v1/overview`: the head of the queue with progress, the sources, the catalog build and
what needs the user. It says when to ask again in `poll_after_seconds`: 2 while something runs, else
30. It takes a handful of queries; whether the catalog is due is looked up at most every 30 seconds.

`GET /api/v1/jobs/{job_id}/events?after=<last id>` returns what is new of one job.

Times are in UTC. No total limit of Spotify is given anywhere: Spotify does not tell it. What is known
is the requests of the last 24 hours, the ceiling the user has set for large jobs, and until when a
refusal lasts.

## Schema

The client is generated from `client/openapi/openapi.json`. After changing a route or a wire model:

```bash
uv run poe openapi
```

A test fails while the committed file is out of date. Operation ids are `<tag>-<function name>`:
renaming either renames what the client calls.

## Migrations

With `UYECAT_DB_MIGRATION_URL` set, to a role that owns the schema, the server applies pending
migrations before it serves; several servers wait for each other. Without it, it changes no schema:
run `uyecat db upgrade`.
