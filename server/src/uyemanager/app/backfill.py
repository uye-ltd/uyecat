"""Rebuild catalog entities from stored responses using an injected decoder."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime

import structlog

from uyecat.app.stop import (
    StopController,
    StopReason,
)
from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampEntityType,
    BandcampItemType,
    BandcampRawPayload,
    BandcampRelease,
)
from uyecat.domain.bandcamp_ports import (
    BandcampParser,
    BandcampUnitOfWork,
    BandcampUnitOfWorkFactory,
)
from uyecat.domain.discogs import (
    DiscogsArtist,
    DiscogsLabel,
    DiscogsRelease,
)
from uyecat.domain.discogs_ports import (
    DiscogsPayloadDecoder,
    DiscogsRepository,
    DiscogsUnitOfWorkFactory,
)
from uyecat.domain.errors import (
    BandcampParseError,
)
from uyecat.domain.harvest import (
    Derived,
    merge,
)
from uyecat.domain.models import (
    RawCursor,
)
from uyecat.domain.ports import (
    PayloadDecoder,
    UnitOfWork,
    UnitOfWorkFactory,
)

log = structlog.get_logger(__name__)

# Told how many payloads each page held, once it is written.
type OnPage = Callable[[int], None]


def _ignore(_read: int) -> None:
    pass


@dataclass(frozen=True, slots=True)
class BackfillReport:
    payloads_read: int
    payloads_skipped: int
    # What the payloads carried: an entity that several of them carry counts each time.
    counters: dict[str, int]
    dry_run: bool
    # Set when payloads were left unread. A replay keeps no bookmark: the next one starts over.
    stop_reason: StopReason | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "payloads_read": self.payloads_read,
            "payloads_skipped": self.payloads_skipped,
            "counters": self.counters,
            "dry_run": self.dry_run,
            "stop_reason": self.stop_reason.value if self.stop_reason else None,
        }


class BackfillUseCase:
    """Replays stored payloads through the current mappers.

    It only fills in attributes, so it creates no task and writes no provenance links: the
    entities already carry the links of whatever task first fetched them.
    """

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        decoder: PayloadDecoder,
        *,
        stop: StopController | None = None,
        batch_size: int = 500,
        on_page: OnPage = _ignore,
    ) -> None:
        self._on_page = on_page
        self._decoder = decoder
        self._uow_factory = uow_factory
        self._stop = stop or StopController()
        self._batch_size = batch_size

    async def execute(
        self,
        *,
        endpoint: str | None = None,
        dry_run: bool = False,
    ) -> BackfillReport:
        counters: Counter[str] = Counter()
        read = skipped = 0
        reason: StopReason | None = None

        async with self._uow_factory() as uow:
            through_id = await uow.payloads.max_raw_payload_id()
        after: RawCursor | None = None
        while True:
            async with self._uow_factory() as uow:
                page = await uow.payloads.raw_payload_page(
                    after=after,
                    through_id=through_id,
                    endpoint=endpoint,
                    limit=self._batch_size,
                )
            if not page or (reason := self._stop.check()):
                break
            derived: list[Derived] = []
            for payload in page:
                decoded = self._decoder.decode(payload)
                if decoded is None:
                    skipped += 1
                    continue
                derived.append(_stamp(decoded, payload.fetched_at))
                _count(decoded, counters)
            if not dry_run:
                # A failed page rolls back; earlier pages are already committed.
                async with self._uow_factory() as uow:
                    await self._write(uow, merge(derived))
                    await uow.commit()
            read += len(page)
            self._on_page(len(page))
            last = page[-1]
            assert last.row_id is not None
            after = RawCursor(last.fetched_at, last.row_id)

        return BackfillReport(
            payloads_read=read,
            payloads_skipped=skipped,
            counters=dict(counters),
            dry_run=dry_run,
            stop_reason=reason,
        )

    async def _write(self, uow: UnitOfWork, derived: Derived) -> None:
        await uow.catalog.upsert_artist_credits(derived.credits)
        await uow.catalog.upsert_artists(derived.artists)
        await uow.catalog.upsert_albums(derived.albums)
        await uow.catalog.upsert_album_stubs(derived.album_stubs)
        await uow.catalog.upsert_playlists(derived.playlists)
        await uow.catalog.upsert_tracks(derived.tracks, links=derived.album_tracks)


def _count(derived: Derived, counters: Counter[str]) -> None:
    counters["artists"] += len(derived.artists)
    counters["albums"] += len(derived.albums)
    counters["album_details"] += len(derived.album_stubs)
    counters["tracks"] += len(derived.tracks)
    counters["playlists"] += len(derived.playlists)


def _stamp(derived: Derived, fetched_at: datetime) -> Derived:
    return Derived(
        artists=[replace(item, fetched_at=fetched_at) for item in derived.artists],
        albums=[replace(item, fetched_at=fetched_at) for item in derived.albums],
        album_stubs=[replace(item, fetched_at=fetched_at) for item in derived.album_stubs],
        tracks=[replace(item, fetched_at=fetched_at) for item in derived.tracks],
        playlists=[replace(item, fetched_at=fetched_at) for item in derived.playlists],
        credits=derived.credits,
    )


def _is_newer(
    stored: BandcampAccount | BandcampRelease, parsed: BandcampAccount | BandcampRelease
) -> bool:
    """Tell whether *stored* was fetched after the document; a stub was never fetched."""
    if stored.is_stub or stored.fetched_at is None or parsed.fetched_at is None:
        return False
    return stored.fetched_at > parsed.fetched_at


class BandcampBackfillUseCase:
    """Replay stored Bandcamp documents through the current parser.

    Bandcamp ``raw_payloads`` holds the newest account and release documents verbatim, so a
    parser fix can be applied without hitting the network. The original fetch timestamp is
    kept, and no task or provenance links are written, exactly like the Spotify backfill.

    A row fetched after its document is left alone and the document counted as skipped:
    with raw payloads switched off a later run updates rows but not documents.
    """

    def __init__(
        self,
        uow_factory: BandcampUnitOfWorkFactory,
        parser: BandcampParser,
        *,
        stop: StopController | None = None,
        batch_size: int = 50,
        on_page: OnPage = _ignore,
    ) -> None:
        self._on_page = on_page
        # A document is a whole page, ~190 KB, so far fewer fit in a batch than API payloads.
        self._uow_factory = uow_factory
        self._parser = parser
        self._stop = stop or StopController()
        self._batch_size = max(1, batch_size)

    async def execute(self, *, dry_run: bool = False) -> BackfillReport:
        async with self._uow_factory() as uow:
            through_id = await uow.bandcamp.max_raw_payload_id()
        counters: Counter[str] = Counter()
        read = skipped = after_id = 0
        reason: StopReason | None = None
        while True:
            # A failed page rolls back; earlier pages are already committed.
            async with self._uow_factory() as uow:
                page = await uow.bandcamp.raw_payload_page(
                    after_id=after_id, through_id=through_id, limit=self._batch_size
                )
                if not page or (reason := self._stop.check()):
                    break
                for payload in page:
                    try:
                        parsed = self._parse(payload)
                    except BandcampParseError:
                        # Raising would stop every later run at this same document.
                        log.warning(
                            "unreadable bandcamp document skipped",
                            row_id=payload.row_id,
                            entity_type=payload.entity_type.value,
                            entity_id=payload.entity_id,
                        )
                        parsed = None
                    if parsed is None:
                        skipped += 1
                    elif isinstance(parsed, BandcampAccount):
                        if await self._replay_account(uow, parsed, dry_run=dry_run):
                            counters["accounts"] += 1
                        else:
                            skipped += 1
                    elif await self._replay_release(uow, parsed, dry_run=dry_run):
                        counters["releases"] += 1
                    else:
                        skipped += 1
                if not dry_run:
                    await uow.commit()
            read += len(page)
            self._on_page(len(page))
            last_id = page[-1].row_id
            assert last_id is not None
            after_id = last_id
        return BackfillReport(
            payloads_read=read,
            payloads_skipped=skipped,
            counters=dict(counters),
            dry_run=dry_run,
            stop_reason=reason,
        )

    async def _replay_account(
        self, uow: BandcampUnitOfWork, account: BandcampAccount, *, dry_run: bool
    ) -> bool:
        """Write the account unless the stored row is newer; say whether it applies."""
        existing = await uow.bandcamp.get_account(account.id)
        if existing is not None:
            if _is_newer(existing, account):
                return False
            if existing.host:
                # A document only knows where a redirect ended, not which host was asked for.
                account = replace(account, host=existing.host)
        if not dry_run:
            await uow.bandcamp.upsert_accounts([account])
        return True

    async def _replay_release(
        self, uow: BandcampUnitOfWork, release: BandcampRelease, *, dry_run: bool
    ) -> bool:
        """Write the release unless the stored row is newer; say whether it applies."""
        existing = await uow.bandcamp.get_release(release.item_type, release.id)
        if existing is not None:
            if _is_newer(existing, release):
                return False
            # The document predates what was learned since: replaying it must not undo that.
            release = replace(release, gone_at=existing.gone_at)
        if not dry_run:
            await uow.bandcamp.upsert_release(release)
        return True

    def _parse(self, payload: BandcampRawPayload) -> BandcampAccount | BandcampRelease | None:
        if payload.entity_type is BandcampEntityType.account:
            return self._parser.parse_account(payload.document)
        release = self._parser.parse_release(payload.document)
        expected_type = BandcampItemType(payload.entity_type.value)
        if release is None or release.item_type is not expected_type:
            return None
        if release.id != payload.entity_id:
            return None
        return release


class DiscogsBackfillUseCase:
    """Replay stored Discogs responses through the current mappers.

    The original fetch time is kept, ``gone_at`` is not touched, and no task or provenance
    links are written. A row fetched after its response is left alone and counted as skipped;
    only a full fetch sets that time, so a skipped row holds nothing older than the response.
    """

    def __init__(
        self,
        uow_factory: DiscogsUnitOfWorkFactory,
        decoder: DiscogsPayloadDecoder,
        *,
        stop: StopController | None = None,
        batch_size: int = 100,
        on_page: OnPage = _ignore,
    ) -> None:
        self._on_page = on_page
        self._uow_factory = uow_factory
        self._decoder = decoder
        self._stop = stop or StopController()
        self._batch_size = max(1, batch_size)

    async def execute(self, *, dry_run: bool = False) -> BackfillReport:
        async with self._uow_factory() as uow:
            through_id = await uow.discogs.max_raw_payload_id()
        counters: Counter[str] = Counter()
        read = skipped = after_id = 0
        reason: StopReason | None = None
        while True:
            # A failed page rolls back; earlier pages are already committed.
            async with self._uow_factory() as uow:
                page = await uow.discogs.raw_payload_page(
                    after_id=after_id, through_id=through_id, limit=self._batch_size
                )
                if not page or (reason := self._stop.check()):
                    break
                for payload in page:
                    entity = self._decoder.decode(payload)
                    if entity is None:
                        # Ids only: stored Discogs content must not be shown.
                        log.warning(
                            "unreadable discogs response skipped",
                            row_id=payload.row_id,
                            entity_type=payload.entity_type.value,
                            entity_id=payload.entity_id,
                        )
                        skipped += 1
                        continue
                    stored = await uow.discogs.fetched_at(payload.entity_type, payload.entity_id)
                    assert payload.fetched_at is not None
                    if stored is not None and stored > payload.fetched_at:
                        skipped += 1
                        continue
                    if not dry_run:
                        await _write_discogs(
                            uow.discogs, replace(entity, fetched_at=payload.fetched_at)
                        )
                    counters[f"{payload.entity_type.value}s"] += 1
                if not dry_run:
                    await uow.commit()
            read += len(page)
            self._on_page(len(page))
            last_id = page[-1].row_id
            assert last_id is not None
            after_id = last_id
        return BackfillReport(
            payloads_read=read,
            payloads_skipped=skipped,
            counters=dict(counters),
            dry_run=dry_run,
            stop_reason=reason,
        )


async def _write_discogs(
    repository: DiscogsRepository, entity: DiscogsArtist | DiscogsLabel | DiscogsRelease
) -> None:
    match entity:
        case DiscogsArtist():
            await repository.upsert_artists([entity])
        case DiscogsLabel():
            await repository.upsert_labels([entity])
        case DiscogsRelease():
            await repository.upsert_release(entity)
