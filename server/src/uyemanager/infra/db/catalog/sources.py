"""Reading the source schemas into a ``SourceSnapshot``. Selects only.

**What does not enter the catalog:**

- anything without a name or title: an identity row minted before its data arrived;
- Discogs and Bandcamp releases never fetched (``is_stub``). A listing entry has no credits,
  barcode or label, so it could be neither matched nor shown; it enters once fetched. A master
  enters with its first fetched release;
- placeholder artists ("Various") and "Not On Label". Such a credit keeps its text only;
- Discogs artists and labels known only from technical credits or as a parent label.

**What does:** Spotify stubs with a name, since a credited artist or an album embedded in a
track is known well enough to match; and releases marked ``gone_at`` that had been fetched. The
release did exist, and dropping it would renumber its group.
"""

from collections import Counter, defaultdict
from collections.abc import AsyncIterator, Iterable
from typing import Any

from sqlalchemy import Select, Text, cast, func, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.bandcamp import (
    BandcampItemType,
)
from uyecat.domain.labels import (
    normalize_label,
)
from uyecat.domain.models import (
    DataSource,
)
from uyecat.domain.normalization import (
    is_placeholder_artist,
    is_self_released,
    normalize_artist,
    normalize_text,
    strip_disambiguation,
    strip_featuring,
)
from uyemanager.domain.barcodes import (
    normalize_barcode,
)
from uyemanager.domain.catalog import (
    CatalogSource,
    Credit,
    EditionLabel,
    ReleaseType,
    SourceArtist,
    SourceEdition,
    SourceKey,
    SourceLabel,
    SourceMaster,
    SourceSnapshot,
)
from uyemanager.domain.matching import (
    type_from_discogs,
    type_from_spotify,
    type_from_tracks,
    year_of,
)
from uyemanager.domain.versions import (
    parse_title,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampAccountRow,
    BandcampReleaseRow,
    BandcampTrackRow,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsArtistRow,
    DiscogsLabelRow,
    DiscogsMasterRow,
    DiscogsReleaseArtistRow,
    DiscogsReleaseFormatRow,
    DiscogsReleaseIdentifierRow,
    DiscogsReleaseLabelRow,
    DiscogsReleaseRow,
    DiscogsReleaseTrackRow,
)
from uyemanager.infra.db.models import (
    AlbumArtistRow,
    AlbumExternalIdRow,
    AlbumRow,
    ArtistExternalIdRow,
    ArtistRow,
)

_PAGE = 5000

# Album artists in credit order, as one array per album.
_ALBUM_ARTISTS = (
    select(
        func.array_agg(
            aggregate_order_by(
                AlbumArtistRow.artist_id, AlbumArtistRow.position, AlbumArtistRow.artist_id
            )
        )
    )
    .where(AlbumArtistRow.album_id == AlbumRow.id)
    .correlate(AlbumRow)
    .scalar_subquery()
)


def bandcamp_artist(account_id: int, text: str) -> tuple[str, SourceKey] | None:
    """Return the name and key of a free text credit, or ``None`` when it is blank.

    One artist per seller: two sellers may name two artists alike, and the matching decides
    whether they are one.
    """
    name = strip_featuring(text) or text.strip()
    if not name:
        return None
    return name, SourceKey(CatalogSource.bandcamp, f"{account_id}:{normalize_artist(name)}")


class SourceReader:
    """Fills one snapshot. Rows are streamed, so only the slim records stay in memory."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._snapshot = SourceSnapshot()
        self._spellings: defaultdict[SourceKey, Counter[str]] = defaultdict(Counter)

    async def read(self) -> SourceSnapshot:
        await self._spotify()
        await self._discogs()
        await self._bandcamp()
        for key, names in self._spellings.items():
            # Free text has many spellings: keep the usual one.
            name = min(names, key=lambda spelling: (-names[spelling], spelling))
            name_key = key.key if key.source is CatalogSource.spotify else normalize_label(name)
            self._snapshot.labels[key] = SourceLabel(key, name, name_key)
        return self._snapshot

    async def _stream(self, statement: Select[Any]) -> AsyncIterator[Any]:
        result = await self._session.stream(statement.execution_options(yield_per=_PAGE))
        async for row in result:
            yield row

    def _text_label(
        self, key: SourceKey, text: str, credited: Iterable[Credit]
    ) -> tuple[EditionLabel, ...]:
        """Register a free text label, unless it only says who released their own music."""
        name = text.strip()
        own = {normalize_text(credit.name) for credit in credited}
        if not normalize_label(name) or is_self_released(name) or normalize_text(name) in own:
            return ()
        self._spellings[key][name] += 1
        return (EditionLabel(key),)

    # -- Spotify -----------------------------------------------------------------------------

    async def _spotify(self) -> None:
        by_id: dict[int, Credit] = {}
        async for row in self._stream(
            select(ArtistRow.id, ArtistRow.name, ArtistExternalIdRow.external_id)
            .join(ArtistExternalIdRow, ArtistExternalIdRow.artist_id == ArtistRow.id)
            .where(ArtistExternalIdRow.source == DataSource.spotify)
        ):
            name = row.name.strip()
            if name:
                key = SourceKey(CatalogSource.spotify, row.external_id)
                by_id[row.id] = self._artist(key, name)

        async for row in self._stream(
            select(
                AlbumRow.name,
                cast(AlbumRow.album_type, Text).label("album_type"),
                AlbumRow.release_date_raw,
                AlbumRow.label,
                AlbumRow.upc,
                AlbumRow.ean,
                AlbumExternalIdRow.external_id,
                _ALBUM_ARTISTS.label("artist_ids"),
            )
            .join(AlbumExternalIdRow, AlbumExternalIdRow.album_id == AlbumRow.id)
            .where(AlbumExternalIdRow.source == DataSource.spotify)
        ):
            self._spotify_album(row, by_id)

    def _artist(self, key: SourceKey, name: str, variations: Iterable[str] = ()) -> Credit:
        """Register an artist and return the credit to share between its releases."""
        if is_placeholder_artist(name):
            return Credit(name)
        names = {normalize_artist(spelling) for spelling in (name, *variations)} - {""}
        self._snapshot.artists[key] = SourceArtist(key, name, frozenset(names))
        return Credit(name, key)

    def _spotify_album(self, row: Any, by_id: dict[int, Credit]) -> None:  # noqa: ANN401
        if not row.name.strip():
            return
        key = SourceKey(CatalogSource.spotify, row.external_id)
        title = parse_title(row.name)
        credited = tuple(by_id[i] for i in row.artist_ids or () if i in by_id)
        label = row.label or ""
        codes = {normalize_barcode(code) for code in (row.upc, row.ean) if code}
        self._snapshot.editions[key] = SourceEdition(
            key=key,
            work=key,
            title=row.name.strip(),
            year=year_of(row.release_date_raw),
            type=type_from_spotify(row.album_type, title),
            barcodes=tuple(sorted(code for code in codes if code)),
            credits=credited,
            labels=self._text_label(
                SourceKey(CatalogSource.spotify, normalize_label(label)), label, credited
            ),
        )

    # -- Discogs -----------------------------------------------------------------------------

    async def _discogs(self) -> None:
        credited = await self._discogs_credits()
        labels = await self._discogs_labels()
        barcodes: defaultdict[int, set[str]] = defaultdict(set)
        identifier = DiscogsReleaseIdentifierRow
        async for row in self._stream(
            select(identifier.release_id, identifier.barcode_normalized).where(
                identifier.barcode_normalized.is_not(None)
            )
        ):
            barcodes[row.release_id].add(row.barcode_normalized)
        descriptions: defaultdict[int, list[str]] = defaultdict(list)
        async for row in self._stream(
            select(DiscogsReleaseFormatRow.release_id, DiscogsReleaseFormatRow.descriptions)
        ):
            descriptions[row.release_id].extend(row.descriptions)
        track = DiscogsReleaseTrackRow
        track_counts: dict[int, int] = {}
        async for row in self._stream(
            select(track.release_id, func.count().label("tracks"))
            .where(track.type == "track")
            .group_by(track.release_id)
        ):
            track_counts[row.release_id] = row.tracks

        async for row in self._stream(
            select(
                DiscogsReleaseRow.id,
                DiscogsReleaseRow.master_id,
                DiscogsReleaseRow.title,
                DiscogsReleaseRow.year,
                DiscogsReleaseRow.released,
            ).where(DiscogsReleaseRow.is_stub.is_(False), DiscogsReleaseRow.title != "")
        ):
            key = SourceKey(CatalogSource.discogs, str(row.id))
            work = f"master:{row.master_id}" if row.master_id else f"release:{row.id}"
            self._snapshot.editions[key] = SourceEdition(
                key=key,
                work=SourceKey(CatalogSource.discogs, work),
                title=row.title,
                year=row.year or year_of(row.released),
                type=type_from_discogs(
                    descriptions.get(row.id, ()),
                    track_counts.get(row.id, 0),
                    parse_title(row.title),
                ),
                barcodes=tuple(sorted(barcodes.get(row.id, ()))),
                credits=tuple(credited.get(row.id, ())),
                labels=tuple(labels.get(row.id, ())),
            )
        async for row in self._stream(
            select(DiscogsMasterRow.id, DiscogsMasterRow.title, DiscogsMasterRow.year)
        ):
            master = SourceKey(CatalogSource.discogs, f"master:{row.id}")
            self._snapshot.masters[master] = SourceMaster(row.title, row.year or None)

    async def _discogs_credits(self) -> dict[int, list[Credit]]:
        """Register artists that are fetched, or credited or featured on a fetched release."""
        credit = DiscogsReleaseArtistRow
        featured = credit.role.ilike("%featuring%")
        rows = [
            row
            async for row in self._stream(
                select(
                    credit.release_id, credit.artist_id, credit.name, credit.anv, credit.is_extra
                )
                .where(or_(credit.is_extra.is_(False), featured))
                .order_by(credit.release_id, credit.position)
            )
        ]
        variations: defaultdict[int, set[str]] = defaultdict(set)
        for row in rows:
            if row.artist_id is not None:
                variations[row.artist_id] |= {row.anv} - {""} if not row.is_extra else set()
        known: dict[int, Credit] = {}
        artist = DiscogsArtistRow
        async for row in self._stream(
            select(artist.id, artist.name, artist.is_stub).where(artist.name != "")
        ):
            if not row.is_stub or row.id in variations:
                key = SourceKey(CatalogSource.discogs, str(row.id))
                name = strip_disambiguation(row.name).strip()
                known[row.id] = self._artist(key, name, sorted(variations.get(row.id, ())))
        credited: defaultdict[int, list[Credit]] = defaultdict(list)
        for row in rows:
            if not row.is_extra and row.name.strip():
                text_only = Credit(strip_disambiguation(row.name).strip())
                credited[row.release_id].append(known.get(row.artist_id, text_only))
        return credited

    async def _discogs_labels(self) -> dict[int, list[EditionLabel]]:
        credit = DiscogsReleaseLabelRow
        rows = [
            row
            async for row in self._stream(
                select(credit.release_id, credit.label_id, credit.catno)
                .where(credit.label_id.is_not(None))
                .order_by(credit.release_id, credit.position)
            )
        ]
        used = {row.label_id for row in rows}
        label = DiscogsLabelRow
        async for row in self._stream(
            select(label.id, label.name, label.is_stub).where(label.name != "")
        ):
            name = strip_disambiguation(row.name).strip()
            if (row.is_stub and row.id not in used) or not name or is_self_released(name):
                continue
            key = SourceKey(CatalogSource.discogs, str(row.id))
            self._snapshot.labels[key] = SourceLabel(key, name, normalize_label(name))
        labels: defaultdict[int, list[EditionLabel]] = defaultdict(list)
        for row in rows:
            key = SourceKey(CatalogSource.discogs, str(row.label_id))
            if key in self._snapshot.labels:
                catno = "" if row.catno.casefold() == "none" else row.catno
                labels[row.release_id].append(EditionLabel(key, catno))
        return labels

    # -- Bandcamp ----------------------------------------------------------------------------

    async def _bandcamp(self) -> None:
        accounts: dict[int, Any] = {}
        async for row in self._stream(
            select(BandcampAccountRow.id, BandcampAccountRow.name, BandcampAccountRow.is_label)
        ):
            accounts[row.id] = row
            name = row.name.strip()
            if row.is_label and name and not is_self_released(name):
                key = SourceKey(CatalogSource.bandcamp, f"account:{row.id}")
                self._snapshot.labels[key] = SourceLabel(key, name, normalize_label(name))
        track = BandcampTrackRow
        tracks: defaultdict[tuple[str, int], list[str]] = defaultdict(list)
        async for row in self._stream(
            select(track.item_type, track.release_id, track.artist).order_by(
                track.item_type, track.release_id, track.sequence
            )
        ):
            tracks[row.item_type, row.release_id].append(row.artist)
        async for row in self._stream(
            select(BandcampReleaseRow)
            .where(BandcampReleaseRow.is_stub.is_(False), BandcampReleaseRow.title != "")
            .order_by(BandcampReleaseRow.item_type, BandcampReleaseRow.id)
        ):
            release: BandcampReleaseRow = row[0]
            self._bandcamp_release(
                release, accounts[release.account_id], tracks[release.item_type, release.id]
            )

    def _bandcamp_credit(self, account_id: int, text: str) -> Credit | None:
        """Register a free text credit."""
        artist = bandcamp_artist(account_id, text)
        if artist is None:
            return None
        name, key = artist
        known = self._snapshot.artists.get(key)
        return Credit(known.name, key) if known else self._artist(key, name)

    def _bandcamp_release(
        self,
        row: BandcampReleaseRow,
        account: Any,  # noqa: ANN401
        track_artists: list[str],
    ) -> None:
        key = SourceKey(CatalogSource.bandcamp, f"{row.item_type}:{row.id}")
        own_name = "" if account.is_label else account.name
        main = self._bandcamp_credit(account.id, row.artist.strip() or own_name)
        credited = (main,) if main else ()
        heard = {
            credit
            for name in track_artists
            if (credit := self._bandcamp_credit(account.id, name)) and credit.artist
        }
        is_track = row.item_type == BandcampItemType.track
        self._snapshot.editions[key] = SourceEdition(
            key=key,
            work=key,
            title=row.title.strip(),
            year=row.release_date.year if row.release_date else None,
            type=ReleaseType.single
            if is_track
            else type_from_tracks(len(track_artists), parse_title(row.title)),
            barcodes=(row.upc_normalized,) if row.upc_normalized else (),
            credits=credited,
            labels=self._bandcamp_label(row.label, account, credited),
            appearances=tuple(sorted(heard - set(credited), key=lambda c: c.name)),
        )

    def _bandcamp_label(
        self,
        text: str,
        account: Any,  # noqa: ANN401
        credited: Iterable[Credit],
    ) -> tuple[EditionLabel, ...]:
        """Resolve the label of a release: its text, or the label account that sells it."""
        seller = SourceKey(CatalogSource.bandcamp, f"account:{account.id}")
        sold_by_label = seller in self._snapshot.labels
        name_key = normalize_label(text)
        if sold_by_label and name_key in {"", self._snapshot.labels[seller].name_key}:
            return (EditionLabel(seller),)
        return self._text_label(
            SourceKey(CatalogSource.bandcamp, f"name:{name_key}"), text, credited
        )
