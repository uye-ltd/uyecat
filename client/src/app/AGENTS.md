# app layer

Wires the application together; the only layer that knows every other one.

- `main.tsx`: fonts, stored theme, runtime config, logger, MSW when enabled, `App`.
- `composition/`: `createDependencies()` binds ports to adapters. Add a new repository to `AppDependencies` and `AppProviders`. Its query client reads the session again after a 401 or `editor_required`.
- `router/`: code-based routes, each with `head: title('<Page>')`, children of the pathless `session` route.
- `layouts/`: `SessionGate` (sign-in and no-access screens), `AppShell` (rail; bar above on narrow screens, keys at the bottom on a phone). A new section is an entry of `GROUPS` in `app-shell.tsx`.
- `styles/`: tokens and global CSS, the only place for raw values.
