# API Reference

Auto-generated from source docstrings. Each page corresponds to a module of the `uyecat` package.
Dependencies point inwards: `domain` ← `app` ← `infra` / `cli`.

| Package or module | Purpose |
|-------------------|---------|
| `uyecat.main` | Entry point: sets up logging and the console, runs the CLI |
| `uyecat.cli` | Typer commands, Rich rendering, the async bridge |
| `uyecat.app` | Use cases: scraping, library sweeps, backfill, catalog build, queries |
| `uyecat.domain` | Entities, ports (Protocols), errors, matching rules; no I/O |
| `uyecat.infra` | API clients (Spotify, Discogs, Bandcamp) and the database |
| `uyecat.core` | Settings and the composition root |
| `uyecat.utils` | Console, logging, output formatting |
