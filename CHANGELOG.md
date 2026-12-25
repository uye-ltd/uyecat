# Changelog

History up to v0.5.0; this file is no longer updated, later changes are in the Git log.

## v0.5.0 (2026-12-22)

### BREAKING CHANGE

- environment variables use the UYECAT_ prefix instead of
SPOTIFY_SCRAPER_, the command is uyecat, and compose uses the volume uyecat_pgdata.

### Feat

- **tasks**: keep one task journal for every source in ops.tasks
- **catalog**: add discography views and match review
- **catalog**: match sources and build the unified catalog
- **bandcamp**: add the collection scaffold without fetching or parsing
- **discogs**: collect artists and labels from the Discogs API
- **discogs**: add the discogs schema, domain models and repository
- **db**: move the Spotify tables into their own schema
- expose blue track playback versions
- library & task packages
- initial implementation

### Fix

- **deepen**: end the run at once when the credentials are refused
- **show**: prefer the exact artist name and take wildcards literally
- **log**: keep one line per http request out of the log
- **auth**: retry a token request that failed in passing
- **scrape**: remember a quota refusal of the very first request
- **cli**: report infrastructure failures as one message
- **auth**: finish the login when the browser opens other connections
- **library**: count and price in status what deepen would walk
- **scrape**: continue where an interrupted walk stopped
- **discogs**: step over a release that cannot be fetched, and never hold a transaction open during a request
- **deepen**: step over an artist that cannot be fetched
- **db**: escape reserved characters in the database password
- **config**: make .env.example load as documented
- **deps**: update vulnerable transitive packages
- **migrations**: ignore the search path of a user named like a schema

### Refactor

- remove code nothing calls
- **scrape**: give the artist walk its stop controller once
- **db**: write full and simplified albums through one method
- **db**: share the session handling of the units of work
- **http**: share pacing, retries and decoding between the API clients
- rename the project to uyecat
- restructure into app/infra layers and split repositories

### Perf

- **scrape**: ask for the full tracks of a whole batch at once
- **show**: count the tracks of one artist, not of the whole database
- **http**: hold back every request while a 429 is waited out

## v0.4.4 (2026-07-06)

### Fix

- deploy docs via GitHub Actions Pages and bound uv_build

## v0.4.3 (2026-07-06)

### Fix

- unbreak docs build by upgrading mkdocs tooling for pygments 2.20

## v0.4.2 (2026-07-06)

### Fix

- upgrade dependencies for security advisories and scope pip-audit to project deps

## v0.4.1 (2026-03-15)

### Fix

- pytest-cov improvements

## v0.4.0 (2026-03-15)

### Feat

- add github token to workflow
- major update

### Fix

- trivy cicd job
- console layout test

### Refactor

- update deps
- project cleanup
- tests refactor
- tests refactor
- tests refactor
- tests refactor

## v0.2.0 (2025-07-05)

### Feat

- proper structure & utils
- proper structure & utils
- proper structure & utils
- first blueprint
- first blueprint

## v0.1.0 (2025-07-01)
