---
name: check
description: Run the full local verification suite of server/ (format, lint, import contracts, types, tests with coverage, the library on its own) and report results. Use before handing work back or when asked to verify changes.
---

# Verify changes

Run in `server/`:

```bash
uv run poe check                # fmt-check, lint, lint-imports, typecheck, test (80% coverage), test-lib
uv run poe test-migrations-17   # when models or migrations changed
uv run poe audit                # when dependencies changed
```

From the repository root, when the Dockerfile, the Compose file or dependencies changed:

```bash
docker compose config --quiet && docker compose build
```

Database tests need Docker. The whole suite takes several minutes; `poe quick` (lint, import
contracts, types) and `poe test-fast -k <name>` serve while iterating.

Rules:

- Fix causes, not symptoms. Do not lower thresholds, disable rules, relax import contracts or add
  suppressions to pass. Explain a necessary suppression at the affected line.
- Formatting failures: run `uv run poe fmt` and check the diff.
- `uyecat` (the library) must not import `uyemanager`, a database or a CLI; move the code to the
  side that may.

Report each command, whether it passed, failed or was skipped, and why it was skipped.
