"""The user's decisions about matches, and what they are shown to make them.

**Discogs content is read by ``describe_discogs`` alone**, which only the web interface may call:
it gives every description its fetch date. ``describe``, which the command line shows, has no query
for Discogs and drops its keys; ``exists`` only answers yes or no.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Integer,
    Select,
    and_,
    case,
    delete,
    exists,
    false,
    func,
    literal,
    or_,
    select,
    union_all,
)
from sqlalchemy.dialects.postgresql import aggregate_order_by, insert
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
    strip_disambiguation,
    strip_featuring,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    Decision,
    DecisionChange,
    LinkStatus,
    MatchDecision,
    MatchMethod,
    PendingPair,
    SourceInfo,
    SourceKey,
    StoredDecision,
)
from uyemanager.domain.matching import (
    year_of,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampAccountRow,
    BandcampReleaseRow,
    BandcampTrackRow,
)
from uyemanager.infra.db.browse.keyset import (
    read_page,
)
from uyemanager.infra.db.browse.provenance import (
    provenance,
)
from uyemanager.infra.db.catalog.models import (
    CatalogArtistLinkRow,
    CatalogBuildStateRow,
    CatalogGroupLinkRow,
    CatalogLabelLinkRow,
    CatalogMatchDecisionRow,
    CatalogReleaseLinkRow,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsArtistRow,
    DiscogsLabelRow,
    DiscogsReleaseArtistRow,
    DiscogsReleaseRow,
)
from uyemanager.infra.db.models import (
    AlbumArtistRow,
    AlbumExternalIdRow,
    AlbumRow,
    ArtistExternalIdRow,
    ArtistRow,
)

# In the order worth reviewing: a decision on an artist settles many of its groups.
_LINKS: Mapping[CatalogKind, type[Any]] = {
    CatalogKind.artist: CatalogArtistLinkRow,
    CatalogKind.label: CatalogLabelLinkRow,
    CatalogKind.group: CatalogGroupLinkRow,
    CatalogKind.release: CatalogReleaseLinkRow,
}


def _pair_is(decision: MatchDecision) -> ColumnElement[bool]:
    row = CatalogMatchDecisionRow
    return and_(
        row.entity_type == decision.kind.value,
        row.left_source == decision.left.source.value,
        row.left_key == decision.left.key,
        row.right_source == decision.right.source.value,
        row.right_key == decision.right.key,
    )


def _pending_links(kind: CatalogKind, rank: int) -> Select[Any]:
    """Select the suggestions of one kind that have no decision yet, in either order."""
    link, row = _LINKS[kind], CatalogMatchDecisionRow
    decided = exists().where(
        row.entity_type == kind.value,
        or_(
            and_(
                row.left_source == link.source,
                row.left_key == link.source_key,
                row.right_source == link.matched_source,
                row.right_key == link.matched_key,
            ),
            and_(
                row.right_source == link.source,
                row.right_key == link.source_key,
                row.left_source == link.matched_source,
                row.left_key == link.matched_key,
            ),
        ),
    )
    return select(
        literal(rank).label("rank"),
        literal(kind.value).label("kind"),
        link.source,
        link.source_key,
        link.matched_source,
        link.matched_key,
        link.method,
        link.confidence,
    ).where(link.status == LinkStatus.pending.value, ~decided)


def _credited_name(text: str) -> str:
    """Fold a Bandcamp credit as the build does when it makes a key of it."""
    return normalize_artist(strip_featuring(text) or text.strip())


def _item(key: str) -> tuple[str, int]:
    item_type, _, item_id = key.partition(":")
    return BandcampItemType(item_type).value, int(item_id)


class SqlAlchemyDecisionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- review ------------------------------------------------------------------------------

    async def pending(
        self, kind: CatalogKind | None, limit: int, cursor: str | None = None
    ) -> tuple[int, Sequence[PendingPair], str | None]:
        links = union_all(
            *(
                _pending_links(each, rank)
                for rank, each in enumerate(_LINKS)
                if kind in {None, each}
            )
        ).subquery()
        total = await self._session.scalar(select(func.count()).select_from(links)) or 0
        # All ascending, so that one row comparison finds the place; the confidence turned round.
        surest = -func.cast(func.round(links.c.confidence * 100), Integer)
        rows, following = await read_page(
            self._session,
            select(links),
            order="pending",
            by=[
                (surest, int),
                (links.c.rank, int),
                (links.c.source, str),
                (links.c.source_key, str),
                (links.c.matched_source, str),
                (links.c.matched_key, str),
            ],
            descending=False,
            cursor=cursor,
            limit=limit,
        )
        return (
            total,
            [
                PendingPair(
                    kind=CatalogKind(row.kind),
                    first=SourceKey(CatalogSource(row.source), row.source_key),
                    second=SourceKey(CatalogSource(row.matched_source), row.matched_key),
                    method=MatchMethod(row.method),
                    # Stored as REAL; more digits would be noise.
                    confidence=round(row.confidence, 2),
                )
                for row in rows
            ],
            following,
        )

    async def decided(
        self, kind: CatalogKind | None, limit: int, cursor: str | None = None
    ) -> tuple[Sequence[StoredDecision], str | None]:
        row = CatalogMatchDecisionRow
        built_at = select(CatalogBuildStateRow.built_at).scalar_subquery()
        statement = select(row, func.coalesce(row.decided_at < built_at, false()).label("applied"))
        if kind is not None:
            statement = statement.where(row.entity_type == kind.value)
        keys = (row.entity_type, row.left_source, row.left_key, row.right_source, row.right_key)
        rows, following = await read_page(
            self._session,
            statement,
            order="decided",
            by=[(row.decided_at.expression, datetime), *((k.expression, str) for k in keys)],
            descending=True,
            cursor=cursor,
            limit=limit,
        )
        return [
            StoredDecision(
                MatchDecision(
                    CatalogKind(found.entity_type),
                    SourceKey(CatalogSource(found.left_source), found.left_key),
                    SourceKey(CatalogSource(found.right_source), found.right_key),
                    Decision(found.decision),
                ),
                found.decided_at,
                applied,
            )
            for found, applied in ((r[0], r.applied) for r in rows)
        ], following

    async def describe_discogs(
        self, kind: CatalogKind, keys: Iterable[SourceKey]
    ) -> Mapping[SourceKey, SourceInfo]:
        wanted = [key for key in keys if key.source is CatalogSource.discogs]
        stored = await provenance(self._session, kind, wanted)
        releases: dict[SourceKey, int] = {}
        if kind in (CatalogKind.group, CatalogKind.release):
            releases = await self._discogs_editions(wanted)
        artists, years = await self._discogs_facts(releases.values())
        return {
            key: SourceInfo(
                name=record.name,
                artists=artists.get(releases.get(key, 0), ""),
                year=years.get(releases.get(key, 0)),
                url=record.url,
                fetched_at=record.fetched_at,
            )
            for key, record in stored.items()
        }

    async def _discogs_editions(self, keys: Sequence[SourceKey]) -> dict[SourceKey, int]:
        """Name a release that stands for each key: itself, or one edition of a master."""
        found: dict[SourceKey, int] = {}
        masters: dict[int, SourceKey] = {}
        for key in keys:
            form, _, number = key.key.rpartition(":")
            if form == "master":
                masters[int(number)] = key
            else:
                found[key] = int(number)
        release = DiscogsReleaseRow
        rows = await self._session.execute(
            select(release.master_id, func.min(release.id))
            .where(release.master_id.in_(masters), release.is_stub.is_(False))
            .group_by(release.master_id)
        )
        return found | {masters[master]: edition for master, edition in rows}

    async def _discogs_facts(
        self, release_ids: Iterable[int]
    ) -> tuple[dict[int, str], dict[int, int]]:
        """Return the main artists and the year of releases."""
        ids = list(release_ids)
        credit, release = DiscogsReleaseArtistRow, DiscogsReleaseRow
        artists = await self._session.execute(
            select(
                credit.release_id,
                func.string_agg(credit.name, aggregate_order_by(literal(", "), credit.position)),
            )
            .where(credit.release_id.in_(ids), credit.is_extra.is_(False))
            .group_by(credit.release_id)
        )
        years = await self._session.execute(
            select(release.id, release.year).where(release.id.in_(ids), release.year.is_not(None))
        )
        return dict(artists.tuples().all()), {key: year for key, year in years.tuples() if year}

    async def describe(
        self, kind: CatalogKind, keys: Iterable[SourceKey]
    ) -> Mapping[SourceKey, SourceInfo]:
        by_source: defaultdict[CatalogSource, list[str]] = defaultdict(list)
        for key in keys:
            by_source[key.source].append(key.key)
        spotify = by_source.get(CatalogSource.spotify, [])
        bandcamp = by_source.get(CatalogSource.bandcamp, [])
        found: dict[SourceKey, SourceInfo] = {}
        if kind is CatalogKind.artist:
            found |= await self._spotify_artists(spotify)
            found |= await self._bandcamp_artists(bandcamp)
        elif kind is CatalogKind.label:
            found |= {SourceKey(CatalogSource.spotify, key): SourceInfo(key) for key in spotify}
            found |= await self._bandcamp_labels(bandcamp)
        else:
            found |= await self._spotify_albums(spotify)
            found |= await self._bandcamp_releases(bandcamp)
        return found

    async def _spotify_artists(self, keys: Sequence[str]) -> dict[SourceKey, SourceInfo]:
        ids = ArtistExternalIdRow
        rows = await self._session.execute(
            select(ids.external_id, ArtistRow.name)
            .join(ArtistRow, ArtistRow.id == ids.artist_id)
            .where(ids.source == DataSource.spotify, ids.external_id.in_(keys))
        )
        return {SourceKey(CatalogSource.spotify, key): SourceInfo(name) for key, name in rows}

    async def _spotify_albums(self, keys: Sequence[str]) -> dict[SourceKey, SourceInfo]:
        ids, credit = AlbumExternalIdRow, AlbumArtistRow
        artists = (
            select(
                func.string_agg(ArtistRow.name, aggregate_order_by(literal(", "), credit.position))
            )
            .select_from(credit)
            .join(ArtistRow, ArtistRow.id == credit.artist_id)
            .where(credit.album_id == AlbumRow.id)
            .correlate(AlbumRow)
            .scalar_subquery()
        )
        rows = await self._session.execute(
            select(ids.external_id, AlbumRow.name, AlbumRow.release_date_raw, artists)
            .join(AlbumRow, AlbumRow.id == ids.album_id)
            .where(ids.source == DataSource.spotify, ids.external_id.in_(keys))
        )
        return {
            SourceKey(CatalogSource.spotify, key): SourceInfo(name, names or "", year_of(released))
            for key, name, released, names in rows
        }

    async def _bandcamp_artists(self, keys: Sequence[str]) -> dict[SourceKey, SourceInfo]:
        """Name an artist by its key: the seller it belongs to gives the page."""
        split = {key: key.partition(":") for key in keys}
        accounts = await self._accounts({int(parts[0]) for parts in split.values()})
        return {
            SourceKey(CatalogSource.bandcamp, key): SourceInfo(
                name, url=_page(accounts.get(int(account)))
            )
            for key, (account, _, name) in split.items()
        }

    async def _bandcamp_labels(self, keys: Sequence[str]) -> dict[SourceKey, SourceInfo]:
        split = {key: key.partition(":") for key in keys}
        accounts = await self._accounts(
            {int(value) for form, _, value in split.values() if form == "account"}
        )
        found: dict[SourceKey, SourceInfo] = {}
        for key, (form, _, value) in split.items():
            account = accounts.get(int(value)) if form == "account" else None
            found[SourceKey(CatalogSource.bandcamp, key)] = SourceInfo(
                account.name if account else value, url=_page(account)
            )
        return found

    async def _accounts(self, ids: Iterable[int]) -> dict[int, BandcampAccountRow]:
        rows = await self._session.scalars(
            select(BandcampAccountRow).where(BandcampAccountRow.id.in_(ids))
        )
        return {row.id: row for row in rows}

    async def _bandcamp_releases(self, keys: Sequence[str]) -> dict[SourceKey, SourceInfo]:
        row = BandcampReleaseRow
        items: defaultdict[str, list[int]] = defaultdict(list)
        for item_type, item_id in map(_item, keys):
            items[item_type].append(item_id)
        if not items:
            return {}
        rows = await self._session.scalars(
            select(row).where(
                or_(*(and_(row.item_type == t, row.id.in_(ids)) for t, ids in items.items()))
            )
        )
        return {
            SourceKey(CatalogSource.bandcamp, f"{r.item_type}:{r.id}"): SourceInfo(
                name=r.title,
                artists=r.artist,
                year=r.release_date.year if r.release_date else None,
                url=r.url or None,
            )
            for r in rows
        }

    # -- existence ---------------------------------------------------------------------------

    async def exists(self, kind: CatalogKind, key: SourceKey) -> bool:
        """Look in the sources, by the naming rules of the build (``sources.py``).

        An entity may exist and still be left out of the catalog, such as a Discogs artist
        known from technical credits only. A decision on it waits, and the build counts it.
        """
        if key.source is CatalogSource.spotify:
            return await self._in_spotify(kind, key.key)
        if key.source is CatalogSource.discogs:
            return await self._in_discogs(kind, key.key)
        return await self._in_bandcamp(kind, key.key)

    async def _in_spotify(self, kind: CatalogKind, key: str) -> bool:
        if kind is CatalogKind.label:
            labels = await self._session.scalars(
                select(AlbumRow.label).where(AlbumRow.label.is_not(None)).distinct()
            )
            return _names_label(labels, key)
        if kind is CatalogKind.artist:
            artist = (await self._spotify_artists([key])).values()
            return any(not is_placeholder_artist(info.name) for info in artist)
        return any(info.name.strip() for info in (await self._spotify_albums([key])).values())

    async def _in_discogs(self, kind: CatalogKind, key: str) -> bool:
        if kind is CatalogKind.artist:
            name = await self._session.scalar(
                select(DiscogsArtistRow.name).where(DiscogsArtistRow.id == int(key))
            )
            return bool(name) and not is_placeholder_artist(name or "")
        if kind is CatalogKind.label:
            name = await self._session.scalar(
                select(DiscogsLabelRow.name).where(DiscogsLabelRow.id == int(key))
            )
            return bool(name) and not is_self_released(strip_disambiguation(name or ""))
        release = DiscogsReleaseRow
        form, _, number = key.rpartition(":")
        wanted: ColumnElement[bool] = (release.master_id if form == "master" else release.id) == (
            int(number)
        )
        if form == "release":
            wanted = and_(wanted, release.master_id.is_(None))
        return bool(
            await self._session.scalar(
                select(exists().where(wanted, release.is_stub.is_(False), release.title != ""))
            )
        )

    async def _in_bandcamp(self, kind: CatalogKind, key: str) -> bool:
        release, account = BandcampReleaseRow, BandcampAccountRow
        fetched = and_(release.is_stub.is_(False), release.title != "")
        if kind is CatalogKind.artist:
            seller, _, name = key.partition(":")
            return await self._credited_by(int(seller), name)
        if kind is CatalogKind.label:
            form, _, value = key.partition(":")
            if form == "account":
                label = await self._session.scalar(
                    select(account.name).where(account.id == int(value), account.is_label)
                )
                return bool((label or "").strip()) and not is_self_released(label or "")
            labels = await self._session.scalars(select(release.label).where(fetched).distinct())
            return _names_label(labels, value)
        item_type, item_id = _item(key)
        return bool(
            await self._session.scalar(
                select(
                    exists().where(release.item_type == item_type, release.id == item_id, fetched)
                )
            )
        )

    async def _credited_by(self, account_id: int, name: str) -> bool:
        """Whether a fetched release of the seller credits this name, or a track of it does."""
        release, account, track = BandcampReleaseRow, BandcampAccountRow, BandcampTrackRow
        sold = and_(
            release.account_id == account_id, release.is_stub.is_(False), release.title != ""
        )
        own = case((account.is_label, ""), else_=account.name)
        credited = union_all(
            select(func.coalesce(func.nullif(func.btrim(release.artist), ""), own))
            .select_from(release)
            .join(account, account.id == release.account_id)
            .where(sold),
            select(track.artist)
            .join(
                release, and_(release.item_type == track.item_type, release.id == track.release_id)
            )
            .where(sold),
        )
        texts = await self._session.scalars(credited)
        return any(
            _credited_name(text) == name and not is_placeholder_artist(text)
            for text in set(texts)
            if text
        )

    # -- decisions ---------------------------------------------------------------------------

    async def save(self, decision: MatchDecision) -> DecisionChange:
        row = CatalogMatchDecisionRow
        before = await self._session.scalar(select(row.decision).where(_pair_is(decision)))
        statement = insert(row).values(
            entity_type=decision.kind.value,
            left_source=decision.left.source.value,
            left_key=decision.left.key,
            right_source=decision.right.source.value,
            right_key=decision.right.key,
            decision=decision.decision.value,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    row.entity_type,
                    row.left_source,
                    row.left_key,
                    row.right_source,
                    row.right_key,
                ],
                set_={"decision": statement.excluded.decision, "decided_at": func.now()},
                where=row.decision != statement.excluded.decision,
            )
        )
        if before is None:
            return DecisionChange.recorded
        same = before == decision.decision.value
        return DecisionChange.unchanged if same else DecisionChange.changed

    async def remove(self, kind: CatalogKind, first: SourceKey, second: SourceKey) -> bool:
        pair = MatchDecision.of(kind, first, second, Decision.reject)
        removed = await self._session.scalars(
            delete(CatalogMatchDecisionRow)
            .where(_pair_is(pair))
            .returning(CatalogMatchDecisionRow.entity_type)
        )
        return bool(removed.all())


def _names_label(texts: Iterable[str | None], key: str) -> bool:
    return any(normalize_label(text) == key and not is_self_released(text or "") for text in texts)


def _page(account: BandcampAccountRow | None) -> str | None:
    return f"https://{account.host}" if account and account.host else None
