# AGENTS.md

Conventions for `client/`, the web interface of uyecat. Each layer in `src/` has its own `AGENTS.md`; read it before editing files there.

## Overview

A React single-page application, served by an nginx image that also proxies the API of `uyecat serve`. Feature-Sliced Design with ports and adapters, TanStack Router, Query and Form, an API client generated from OpenAPI, CSS Modules with design tokens on Base UI, runtime configuration from `/config.js`. The interface is in English, without i18n. Full interface on a desktop; on a phone search, browsing and stopping jobs.

Entry point: `src/app/main.tsx`. Node 24 and pnpm 12, pinned in `mise.toml`.

## Commands

```bash
pnpm install --frozen-lockfile
pnpm dev                         # 127.0.0.1:8041, proxying /api, /auth, /live, /ready to 127.0.0.1:8040
pnpm check                       # fmt:check, typecheck, lint, lint:css, lint:arch, lint:dead, api:check, test (coverage)
pnpm fmt
pnpm test:fast                   # Vitest without coverage
pnpm test:e2e                    # Playwright on the production build; E2E_PORT moves it off 4173
pnpm build
pnpm api:generate / api:check    # the API client from openapi/openapi.json
```

## Rules

- Change dependencies only with `pnpm add` and `pnpm remove`. `pnpm-workspace.yaml` holds the minimum release age, allowed install scripts, peer exceptions and security overrides.
- Do not edit generated files: `src/shared/api/generated/` and `*.module.d.css.ts`. `openapi/openapi.json` is written by the server (`uv run poe openapi` in `server/`) and must not be reformatted.
- Do not lower coverage thresholds, disable lint rules, relax boundaries or add suppressions only to pass checks. A necessary suppression names the rule and gives a reason.
- A new runtime setting goes into `src/shared/config/schema.ts`, `.env.example`, `docs/configuration.md` and `nginx/entrypoint.d/16-runtime-config.envsh`; tests compare them.
- Every setting reaches the browser: never put secrets there.
- No requests to other hosts but the cover images and the Spotify player the CSP allows. Fonts are self-hosted.
- Never show a request limit of a source: none tells it. Show the spend, the ceiling the user set and when a refusal ends.
- Discogs data is shown with the date it was fetched (`discogs_fetched_at`).
- Read [docs/architecture.md](docs/architecture.md), and [docs/design-system.md](docs/design-system.md) before visual work.

## Tests

- Unit tests in `tests/unit/` at the path of the code under test, script tests in `tests/scripts/`, Playwright specs in `tests/e2e/`, helpers in `tests/support/`.
- Query by role and accessible name. MSW handlers in `src/shared/mocks/` serve the API; override one with `server.use(...)`. Unhandled requests and unexpected `console.warn`/`console.error` fail tests.
- E2E specs import `test` from `tests/e2e/fixtures.ts`, which fails on browser console errors, CSP violations included.

## Comments

English, short. Exported functions, components and interfaces get a one-line TSDoc comment; no file headers.
