# Jobs

A job is a wish: "all releases of this artist", "the artists I follow and everything they released".
It becomes steps, each of them one [task](data_model.md#tasks-schema-ops) of one source. The code is in
`src/uyemanager/jobs/`, the tables in the schema `ops`. Runs started from the command line are tasks
without a job. The [worker](#the-worker) runs the steps. Jobs are made through the [API](api.md), which
the web client uses.

## Tables

| Table | Contents |
| --- | --- |
| `jobs` | The goal, the request (sources, confirmed subjects, depth, options), its place in the queue, the repeat |
| `job_steps` | Source, order within the source, task kind, target and params; state, `task_id`, lease, progress, waiting, error |
| `job_events` | What happened, for people to read: started, waits until, finished. Ordinary slices are left out |
| `settings` | Scan settings that differ from their defaults |
| `request_usage` | Requests per source and hour, those of large steps apart |
| `catalog_build` | One row: a build that was asked for, the lease of the worker that builds, the last end |
| `reparse` | One row: [parsing stored responses again](#parsing-stored-responses-again), its lease and progress |
| `notifications` | The outbox of the [messages to the user](#messages-to-the-user) |

`ops.tasks` stays the record of what was done. A step refers to its task, and the task is stored
before the step first runs, so that a run cut off at any point is resumed rather than started over.

The state of a job is not a column. It follows from its steps, and there is no second copy to disagree.

`db reset` keeps `settings` and drops the queue, the usage counts and the outbox. `db downgrade` below
`ab1200000023` drops the queue.

## Goals and what they do

`jobs/goals.py` describes each goal as data: which sources it takes, what it is about, how deep it can
go, and which options each source has. A form is made from it. `jobs/planner.py` turns a request into
steps and touches nothing else.

| Goal | Spotify | Discogs | Bandcamp |
| --- | --- | --- | --- |
| `artist_releases` | `artist_catalog` in the groups chosen | `artist_catalog`, role Main | `artist` |
| `artist_appearances` | `artist_catalog`, all groups with `appears_on` | `artist_catalog`, all roles | `artist` with features |
| `label_releases` | `label` | `label` | `label` |
| `followed_artists` | `followed_artists`, then `deepen` | | |
| `own_playlists` | `my_playlists` (own only), then `deepen` for their artists | | |
| `saved_albums`, `saved_tracks` | the scan of that name, then `deepen` | | |
| `playlist` | `playlist`, then `deepen` for its artists | | |
| `bandcamp_account` | | | `account` |
| `bandcamp_release` | | | `release` |

The goals about a set of artists have a depth: `listed` stops after the scan, `releases` adds the
`deepen` step. For playlists `deepen` takes only artists who are in those playlists now. Artists similar
to others would be one more goal of this kind.

A run looks for what is not stored yet, the first run too: Discogs and Bandcamp read their listings
again (`refresh`), a Spotify walk passes over the albums stored in full (`fresh_since`). The option
`refetch` turns this off for the first run of a job. Repeats ignore it.

When a set is collected, artists walked in the last `stale_after_days` are passed over. A repeat asks
for all of them, or new releases would be found only when the walk of an artist gets old.

## States

| State | Meaning |
| --- | --- |
| `queued` | Can run as soon as its source is free and the steps before it are over |
| `running` | A worker holds the lease |
| `waiting` | Not before `not_before`, because of a spent `quota`, the `daily_ceiling`, or a `retry` |
| `paused` | Until the user continues it |
| `succeeded`, `partial`, `failed`, `cancelled` | Over |

`jobs/transitions.py` holds every change of a step and refuses the others. Of the unfinished steps of a
job, only the first of each source counts for the state of the job, and the liveliest wins: running,
queued, waiting, paused. When all are over, one cancelled step makes the job cancelled, and steps that
disagree make it partial.

- A step that fails takes the later steps of its source with it. One that ends `partial` does not.
- A failed attempt is tried again after 1, 4, 16, 64 and 256 minutes, then the step fails. A slice that
  gets somewhere starts the count again.
- Pausing or cancelling a running step is a request. The worker reads it with its next heartbeat and
  obeys at the next safe boundary; work that ends by itself before that counts as ended.
- `cancelled` always means that the user did it.

## The queue

Each source runs one step at a time, and a unique index makes sure of it. The order is: jobs the user
has moved, then small steps before large ones, then age. A step is large when its price is above
`large_job_requests`, when it has spent that much, or when it is a `deepen`.

A step runs in slices of `slice_requests` requests and goes back to the queue after each. That is how a
small job passes a large one. Large steps of a source together stay below its daily ceiling, counted
over the last 24 hours from `request_usage`; the hour that is only partly within them counts in full.
The default for Spotify is 3000: its refusals on record came after about 3,400 and 5,500 requests within
24 hours. Discogs and Bandcamp limit the rate, not the day, so they have no ceiling unless one is set.

`WorkQueue` (`jobs/work_queue.py`) is what a worker uses:

| Call | What it does |
| --- | --- |
| `claim(source)` | Locks the next step with `SKIP LOCKED`, gives it a lease and stores its task. Returns a `Lease` or nothing |
| `heartbeat(lease, done, total, requests)` | Keeps the lease, notes progress and usage, returns a pause or cancel that was asked for |
| `settle(lease, outcome, done, total, requests)` | Ends the slice and says what became of the job |
| `recover()` | Takes back steps not heard of for two minutes; their tasks say how they went |
| `start_due()` | Starts the repeats that are due |

`requests` are those sent since the last report. A worker that gets `LeaseLostError` has lost the step to
another one: it stops, and reports nothing more.

Every call is one short transaction with row locks only, so it works through a pooler that shares
connections between transactions, and for a role that may only read and write rows.

## The worker

`uyecat worker` (`src/uyemanager/worker/`) runs until it is stopped. It has a loop for each source, one
for the [catalog builds](#catalog-builds), one that [parses stored responses again](#parsing-stored-responses-again),
one that [sends messages](#messages-to-the-user) and one that calls `recover` and `start_due`. They run side by
side in one process and share only the way to stop. A turn that fails is logged and tried again after a
pause that grows to a minute, so a database that is away is waited for. Several workers may run at once.

**A slice** resumes the task of its lease (`resume_spec` with `force`) with a client of its own, since the
budget is compared with all that a client has sent. A heartbeat goes out every five seconds with the
progress and the requests sent since the last one, and the end reports the rest, also after an error. If
the database is away at the end, the slice waits to report it. A worker whose lease was lost cancels the
slice and reports nothing.

Scans of followed artists, saved tracks, saved albums and one playlist run without a budget: they begin
at the beginning every time, so in slices a long one would never end. A request brings fifty items. An
artist or label is read in slices, but its listing is read again in each.

How a slice ends (`worker/outcomes.py`):

| What happened | Result |
| --- | --- |
| The use case succeeded, or saw everything and some of it is missing for good | `succeeded`, `partial` |
| The budget is spent, or the user or the worker asked to stop | `unfinished`: back to the queue |
| A source refused with a time | `quota` until that time, and for at least five minutes |
| Network, 5xx, database, or an error nobody foresaw | `retry` |
| No login or token, a bad target, an endpoint switched off | `failed` |
| A budget was spent and nothing was stored | `retry`, or it would go on like that for ever |

Whether an error may pass is a property of its class: `ScraperError.transient`.

**Stopping.** On SIGTERM or SIGINT every slice ends at its next safe boundary and is handed back; then the
process ends with 0. After `UYECAT_WORKER_STOP_TIMEOUT` seconds, or on a second signal, it ends with 1
without waiting. Then the lease runs out, `recover` hands the step on, and what was stored is not asked for
again.

**Health.** The worker touches `UYECAT_WORKER_ALIVE_FILE` from its event loop, and
`uyecat worker --check` says by its exit code whether that was less than a minute ago. A database or a
source that is away is not a reason to restart the worker, so it does not count.

**Behind PgBouncer** in transaction mode set `UYECAT_DB_PGBOUNCER=true`: asyncpg must not name or cache
prepared statements there. The worker needs no more than to read and write rows and to make temporary
tables.

## Catalog builds

The worker builds the catalog when `BuildStatus` says that it is behind (`jobs/builds.py`):

- by itself, once no step runs or can run, so that it sees whole scans;
- also beside a long queue, when the last build is older than `catalog_max_age_hours`;
- at the next turn when the user has asked for it with `CatalogBuildsUseCase.request`.

It looks once a minute whether it is time; a request is seen at every turn. Builds nobody asked for are at
least ten minutes apart, and after a failure twice as long, doubling up to most of a day. A failure answers the
request, so it is not repeated until the user asks again. A build of a worker that died counts as a
failure. One that was stopped is started again by the next worker.

Scans go on beside a build. It reads the sources in one snapshot and locks none of their rows, and what is
stored meanwhile makes the next build due.

`CatalogBuildsUseCase.show` returns when the catalog was built, why it is behind, whether a build is asked
for or runs, and the last error. The lease is in `ops.catalog_build` because the row
`catalog.build_state` stays locked for as long as a build takes.

## Parsing stored responses again

What [`uyecat backfill`](data_model.md) does for one source, the user can ask of the worker for all
three: `ReparseRequestsUseCase.request`. It is a loop of its own beside the scans and builds, sends no
request to a source and fills in attributes only, after which the catalog is due for a build.

The row `ops.reparse` holds the request, the lease and the progress, so one runs at a time; asking again
while it does changes nothing. A run keeps no bookmark: one whose worker stopped is started over by the
next, and one whose worker died is counted as failed. A failure answers the request.

## Messages to the user

With `UYECAT_NOTIFY_URL` and `UYECAT_NOTIFY_SECRET` set, the user is told in Telegram through
`POST /messages` of the tg-alerter service. Without them nothing is sent and nothing is put aside for
later. "Needs attention" in the web client is the primary place and works without them.

| Message | When | Sound |
| --- | --- | --- |
| Job failed | A step fails for good; not the later steps that fail only because it did | yes |
| Job finished | A job that succeeded or ended `partial` ran at least `notify_long_job_minutes` (30), counted from the start of its first step, waits included. A repeat only if its tasks saw a release no task had seen before | no |
| Spotify login needed | Spotify refuses to renew the login, once per login. A missing scope of the player alone is no event | yes |
| Catalog build failed | The first failure of a row of builds, also of a worker that died | yes |
| Parsing stored responses failed | A reparse fails | yes |
| Test | The user asks on the Settings page (`POST /api/v1/notifications/test`) | yes |

Cancelled jobs and short successful ones end in silence. Kinds are switched off with the settings
`notify_failures`, `notify_finished` and `notify_login`.

**Names.** A message leaves this server, and stored Discogs data is shown by the web client alone. So a
job is named by what the user typed; if that is nothing or a link, by the name of the Spotify or
Bandcamp entry the user confirmed; otherwise by its goal only. No message holds a name or title from
Discogs, the text of an error, a token or the address of a service. An error is told as one of a few
kinds (`jobs/errors.py`). Keep it so when adding a message (`jobs/notices.py`).

**Delivery.** A message is written to `ops.notifications` in the transaction of its event, under a key
that names the event, so it is put in once however many workers there are. The worker claims one with
`SKIP LOCKED`, moving its next attempt a minute ahead, sends it with no transaction open and notes the
end. A service that is away is tried again after 30 seconds, doubling up to 15 minutes, or when it
asks; answers 400, 413 and 422 drop the message; after 24 hours it expires. The id of the row is the
key tg-alerter posts once, so a message claimed by a worker that died may be sent again; tg-alerter
remembers keys in memory only, so after its restart such a repeat would show twice. Rows go after 30
days. The addresses of links come from `UYECAT_NOTIFY_WEB_URL`; without it messages have none.

## Repeats

A job can repeat every day, week or month. The dates are counted in UTC from the moment the repeat was
set: monthly from January 31 is always the last day of the month. The next date is set when a run ends,
so runs never overlap, and any number of missed runs becomes one.

Each run is a job of its own that points to the first one with `repeat_of`. The newest carries the repeat,
so changing or stopping it works from any job of the series. Cancelling a run does not stop the repeat.

A run passes over artists and labels that are [hidden](data_model.md#your-own-data-schema-curation),
with a `skipped_hidden` event. When all of its sources are hidden no job is made and the next date is
set. Jobs already queued keep their steps.

## Preview

`PreviewJobUseCase` asks the sources before a job is made and stores nothing but the requests it spent.

- `find` returns candidates for each source. A name is looked up everywhere; a link in its own source,
  and the name found there in the others. Spotify has no labels, so there the text itself is the subject.
- Without `UYECAT_ALLOW_UNDOCUMENTED` Spotify has no search by label: a preview says so
  (`problem.kind` `disabled`) and a job that names it is refused.
- `cost` prices what was confirmed, as if nothing of it were stored yet. Spotify artists and labels are
  counted from their listing or search, Discogs and Bandcamp from the first page of the listing, sets of
  artists from the artists already known and the average of those walked. `at_least` says that more may
  show up. What cannot be known is `None`.

A source that cannot answer, for want of a token or a login, says so in `problem`; the others still answer.
