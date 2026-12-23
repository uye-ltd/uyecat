"""Rebuild catalog entities from stored responses using an injected decoder."""

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime

import structlog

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
from uyecat.domain.errors import BandcampParseError
from uyecat.domain.harvest import Derived
from uyecat.domain.models import RawCursor
from uyecat.domain.ports import PayloadDecoder, UnitOfWork, UnitOfWorkFactory

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BackfillReport:
    payloads_read: int
    payloads_skipped: int
    counters: dict[str, int]
    dry_run: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "payloads_read": self.payloads_read,
            "payloads_skipped": self.payloads_skipped,
            "counters": self.counters,
            "dry_run": self.dry_run,
        }


class BackfillUseCase:
    """Replays stored payloads through the current mappers.

    It only fills in attributes, so it creates no task and writes no provenance links: the
    entities already carry the links of whatever task first fetched them.
    """

    def __init__(
        self, uow_factory: UnitOfWorkFactory, decoder: PayloadDecoder, *, batch_size: int = 500
    ) -> None:
        self._decoder = decoder
        self._uow_factory = uow_factory
        self._batch_size = batch_size

    async def execute(
        self,
        *,
        endpoint: str | None = None,
        dry_run: bool = False,
    ) -> BackfillReport:
        counters: Counter[str] = Counter()
        read = skipped = 0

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
            if not page:
                break
            batch_counts: Counter[str] = Counter()
            batch_skipped = 0
            # A failed page rolls back; earlier pages are already committed.
            async with self._uow_factory() as uow:
                for payload in page:
                    decoded = self._decoder.decode(payload)
                    if decoded is None:
                        batch_skipped += 1
                        continue
                    derived = _stamp(decoded, payload.fetched_at)
                    if not dry_run:
                        await self._write(uow, derived)
                    _count(derived, batch_counts)
                if not dry_run:
                    await uow.commit()
            counters.update(batch_counts)
            read += len(page)
            skipped += batch_skipped
            last = page[-1]
            assert last.row_id is not None
            after = RawCursor(last.fetched_at, last.row_id)

        return BackfillReport(
            payloads_read=read,
            payloads_skipped=skipped,
            counters=dict(counters),
            dry_run=dry_run,
        )

    async def _write(self, uow: UnitOfWork, derived: Derived) -> None:
        await uow.catalog.upsert_artist_credits(derived.credits)
        await uow.catalog.upsert_artists(derived.artists)
        await uow.catalog.upsert_albums(derived.albums)
        await uow.catalog.upsert_album_stubs(derived.album_stubs)
        await uow.catalog.upsert_playlists(derived.playlists)
        await uow.catalog.upsert_tracks(derived.tracks)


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
        batch_size: int = 50,
    ) -> None:
        # A document is a whole page, ~190 KB, so far fewer fit in a batch than API payloads.
        self._uow_factory = uow_factory
        self._parser = parser
        self._batch_size = max(1, batch_size)

    async def execute(self, *, dry_run: bool = False) -> BackfillReport:
        async with self._uow_factory() as uow:
            through_id = await uow.bandcamp.max_raw_payload_id()
        counters: Counter[str] = Counter()
        read = skipped = after_id = 0
        while True:
            # A failed page rolls back; earlier pages are already committed.
            async with self._uow_factory() as uow:
                page = await uow.bandcamp.raw_payload_page(
                    after_id=after_id, through_id=through_id, limit=self._batch_size
                )
                if not page:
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
            last_id = page[-1].row_id
            assert last_id is not None
            after_id = last_id
        return BackfillReport(
            payloads_read=read,
            payloads_skipped=skipped,
            counters=dict(counters),
            dry_run=dry_run,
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
