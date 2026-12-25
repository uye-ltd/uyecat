"""Read a stored task back into the request that continues it."""

from typing import Any

from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.scan_library import (
    LibrarySource,
    ScanRequest,
)
from uyecat.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampArtistRequest,
    BandcampLabelRequest,
    BandcampReleaseRequest,
)
from uyecat.app.scrape_discogs import (
    TASK_KIND_OF_TARGET,
    DiscogsRequest,
)
from uyecat.app.scrape_label import (
    LabelRequest,
)
from uyecat.app.tasks import (
    REFRESHED,
    RESTARTED,
)
from uyecat.domain.errors import (
    ScraperError,
)
from uyecat.domain.models import (
    AlbumGroup,
    ScrapeTask,
    TaskKind,
    TaskStatus,
)


class TaskResumeError(ScraperError):
    """Stored task parameters or state do not permit resuming."""


def check_resumable(task: ScrapeTask, force: bool) -> None:
    if task.status is TaskStatus.succeeded:
        raise TaskResumeError(f"task {task.id} already succeeded")
    if task.status is TaskStatus.running and not force:
        raise TaskResumeError(
            f"task {task.id} is running; use --force only if that run has stopped"
        )
    if bool(task.params.get("dry_run")):
        raise TaskResumeError(f"task {task.id} was a dry run and cannot be resumed")


def discogs_request(task: ScrapeTask) -> DiscogsRequest:
    targets = {kind: target for target, kind in TASK_KIND_OF_TARGET.items()}
    return DiscogsRequest(
        target_type=targets[task.kind],
        target_id=int(task.target or ""),
        force=_restart_pending(task),
        refresh=_refresh_pending(task),
        all_roles=boolean_param(task.params, "all_roles", False),
        store_raw_payloads=boolean_param(task.params, "store_raw_payloads", True),
    )


def bandcamp_request(
    task: ScrapeTask,
) -> BandcampAccountRequest | BandcampReleaseRequest | BandcampArtistRequest | BandcampLabelRequest:
    target = task.target or ""
    raw = boolean_param(task.params, "store_raw_payloads", True)
    if task.kind is TaskKind.release:
        return BandcampReleaseRequest(target, store_raw_payloads=raw)
    exact = boolean_param(task.params, "exact", False)
    account_url = optional_string_param(task.params, "account_url", None)
    account_id = optional_int_param(task.params, "account_id")
    if task.kind is TaskKind.artist:
        return BandcampArtistRequest(
            target,
            force=_restart_pending(task),
            refresh=_refresh_pending(task),
            store_raw_payloads=raw,
            exact=exact,
            account_url=account_url,
            account_id=account_id,
            strict=boolean_param(task.params, "strict", False),
            with_features=boolean_param(task.params, "with_features", False),
        )
    if task.kind is TaskKind.label:
        return BandcampLabelRequest(
            target,
            force=_restart_pending(task),
            refresh=_refresh_pending(task),
            store_raw_payloads=raw,
            exact=exact,
            account_url=account_url,
            account_id=account_id,
        )
    return BandcampAccountRequest(
        target,
        force=_restart_pending(task),
        refresh=_refresh_pending(task),
        store_raw_payloads=raw,
    )


def _restart_pending(task: ScrapeTask) -> bool:
    """Whether ``--force`` still has to restart the listing: once per task, not per attempt."""
    return boolean_param(task.params, "force", False) and not task.counters.get(RESTARTED)


def _refresh_pending(task: ScrapeTask) -> bool:
    """Whether ``--refresh`` still has to re-open the listing: once per task."""
    return boolean_param(task.params, "refresh", False) and not task.counters.get(REFRESHED)


def artist_request(task: ScrapeTask, defaults: ScrapeRequest) -> ScrapeRequest:
    params = task.params
    return ScrapeRequest(
        reference=task.target or string_param(params, "reference", None),
        market=optional_string_param(params, "market", defaults.market),
        include_groups=album_groups_param(params, defaults.include_groups),
        fetch_tracks=boolean_param(params, "fetch_tracks", defaults.fetch_tracks),
        fetch_full_tracks=boolean_param(params, "fetch_full_tracks", defaults.fetch_full_tracks),
        store_raw_payloads=boolean_param(params, "store_raw_payloads", defaults.store_raw_payloads),
    )


def label_request(task: ScrapeTask) -> LabelRequest:
    params = task.params
    years = params.get("years")
    if years is not None and (not isinstance(years, list) or len(years) != _YEAR_RANGE_SIZE):
        raise TaskResumeError(f"task {task.id} has invalid label years")
    return LabelRequest(
        label=string_param(params, "label", task.target),
        exact=boolean_param(params, "exact", False),
        years=(int(years[0]), int(years[1])) if years else None,
        market=optional_string_param(params, "market", None),
        fetch_tracks=boolean_param(params, "fetch_tracks", True),
        fetch_full_tracks=boolean_param(params, "fetch_full_tracks", True),
        store_raw_payloads=boolean_param(params, "store_raw_payloads", True),
    )


def scan_request(task: ScrapeTask, defaults: ScrapeRequest) -> ScanRequest:
    params = task.params
    return ScanRequest(
        source=LibrarySource(string_param(params, "source", None)),
        target=optional_string_param(params, "target", task.target),
        owned_only=boolean_param(params, "owned_only", False),
        force=boolean_param(params, "force", False),
        market=optional_string_param(params, "market", defaults.market),
        store_raw_payloads=boolean_param(params, "store_raw_payloads", defaults.store_raw_payloads),
        fetch_album_tracks=boolean_param(params, "fetch_album_tracks", defaults.fetch_tracks),
    )


def album_groups_param(
    params: dict[str, Any], fallback: tuple[AlbumGroup, ...]
) -> tuple[AlbumGroup, ...]:
    raw = params.get("include_groups")
    if raw is None:
        return fallback
    if not isinstance(raw, list):
        raise TaskResumeError("task has invalid include_groups")
    return tuple(AlbumGroup(value) for value in raw)


def string_param(params: dict[str, Any], name: str, fallback: str | None) -> str:
    value = params.get(name, fallback)
    if not isinstance(value, str) or not value:
        raise TaskResumeError(f"task has no valid {name}")
    return value


def optional_string_param(params: dict[str, Any], name: str, fallback: str | None) -> str | None:
    value = params.get(name, fallback)
    if value is not None and not isinstance(value, str):
        raise TaskResumeError(f"task has invalid {name}")
    return value


def optional_int_param(params: dict[str, Any], name: str) -> int | None:
    value = params.get(name)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise TaskResumeError(f"task has invalid {name}")
    return value


def boolean_param(params: dict[str, Any], name: str, fallback: bool) -> bool:
    value = params.get(name, fallback)
    if not isinstance(value, bool):
        raise TaskResumeError(f"task has invalid {name}")
    return value


_YEAR_RANGE_SIZE = 2
