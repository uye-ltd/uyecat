---
name: update-api
description: Change or extend the backend API contract (client/openapi/openapi.json), regenerate the typed client, and update adapters, mocks, and tests. Use when an endpoint, request, or response shape changes or a new endpoint is needed.
---

# Update the API contract

1. Change the endpoint in `server/` first (see `server/docs/api.md`), then export the schema there: `uv run poe openapi`. Keep operation ids stable: they become the SDK function names. Never edit or format `client/openapi/openapi.json` by hand.
2. In `client/`: `pnpm api:generate`. Never edit `src/shared/api/generated/`.
3. Update the entity adapter in `src/entities/<entity>/api/` and its port.
4. Update `src/shared/mocks/` so MSW implements the new contract.
5. Run `pnpm check` in `client/` (and `uv run poe check` in `server/`); `pnpm test:e2e` when user flows change.
