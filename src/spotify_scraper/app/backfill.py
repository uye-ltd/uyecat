"""Rebuild catalog entities from stored responses using an injected decoder."""

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime

from spotify_scraper.domain.harvest import Derived
from spotify_scraper.domain.models import RawCursor
from spotify_scraper.domain.ports import PayloadDecoder, UnitOfWork, UnitOfWorkFactory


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
