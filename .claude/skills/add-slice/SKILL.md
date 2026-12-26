---
name: add-slice
description: Add a Feature-Sliced Design slice (entity, feature, widget, or page) or a shared UI component to client/ with the correct structure, public API, tests, and wiring. Use when asked to add a new screen, user action, UI block, domain entity, or design-system component.
---

# Add a slice

Work in `client/`; paths below are relative to it.

1. Pick the layer and read `src/<layer>/AGENTS.md`.
   - A domain noun with data → `entities/<noun>`
   - A user action → `features/<verb>-<noun>`
   - A block combining entities and features, used by a page → `widgets/<name>`
   - A route screen → `pages/<name>`
   - A generic, business-free component → `shared/ui/<name>`
2. Create the slice after an existing one of the same layer: `entities/overview`, `features/sign-out`, `pages/home`, `shared/ui/status`.
   - Entity: domain types in `model/`, the `<Entity>Repository` port with its context provider and hook, query keys and options; the HTTP adapter in `api/` over `@/shared/api`. Wire it in `src/app/composition/`.
   - Feature: a mutation hook in `model/` that invalidates the entity's keys, and the UI in `ui/`.
   - Page: register the route in `src/app/router/router.tsx` with `head: title('<Page>')`, lazily unless it is the first screen, and add its section to `GROUPS` in `src/app/layouts/app-shell.tsx`.
3. Export only what other layers need from `index.ts`.
4. Style with CSS Modules and tokens from `src/app/styles/tokens.css`. Give interactive elements accessible names.
5. Add MSW handlers to `src/shared/mocks/` for new requests. Write tests in `tests/unit/` at the path of the code, querying by role. Show a new shared component on `/_kit`.
6. Run `pnpm check`, and `pnpm test:e2e` for new pages or routes.
