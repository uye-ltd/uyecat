"""Discogs response schemas -> domain entities.

Names are kept exactly as Discogs sends them, disambiguation suffix included
(``Artist (2)``): it is how two artists of one name are told apart, and rewriting it here
would be an identity decision this layer has no business making.
"""

from uyecat.domain.discogs import (
    DiscogsArtist,
    DiscogsLabel,
    DiscogsMaster,
    DiscogsRelease,
    ListedMaster,
    ListedRelease,
    ListingPage,
    ReleaseArtist,
    ReleaseFormat,
    ReleaseIdentifier,
    ReleaseLabel,
    ReleaseTrack,
)
from uyecat.infra.discogs.schemas import (
    ArtistReleasesSchema,
    ArtistSchema,
    CreditSchema,
    FormatSchema,
    LabelReleasesSchema,
    LabelSchema,
    MasterSchema,
    ReleaseSchema,
    TrackSchema,
    VersionsSchema,
)

_YEAR_DIGITS = 4
# What the columns hold. Users type most of these numbers, and Discogs checks few of them.
_MAX_SMALLINT = 2**15 - 1
_MAX_INTEGER = 2**31 - 1
_MAX_BIGINT = 2**63 - 1


def _year(value: int | None) -> int | None:
    """Discogs writes ``0`` for an unknown year."""
    return value if value and 0 < value <= _MAX_SMALLINT else None


def _ref(value: int | None) -> int | None:
    """Discogs writes ``0`` for a reference to no entity."""
    return value if value and 0 < value <= _MAX_BIGINT else None


def artist(schema: ArtistSchema) -> DiscogsArtist:
    return DiscogsArtist(
        id=schema.id,
        name=schema.name,
        real_name=schema.realname,
        profile=schema.profile,
        data_quality=schema.data_quality,
    )


def label(schema: LabelSchema) -> DiscogsLabel:
    parent = schema.parent_label
    return DiscogsLabel(
        id=schema.id,
        name=schema.name,
        profile=schema.profile,
        contact_info=schema.contact_info,
        data_quality=schema.data_quality,
        parent_label_id=_ref(parent.id) if parent else None,
        parent_label_name=parent.name if parent else "",
    )


def master(schema: MasterSchema) -> DiscogsMaster:
    return DiscogsMaster(
        id=schema.id,
        title=schema.title,
        year=_year(schema.year),
        main_release_id=_ref(schema.main_release),
        data_quality=schema.data_quality,
    )


def _credit(credit: CreditSchema, *, is_extra: bool) -> ReleaseArtist:
    return ReleaseArtist(
        name=credit.name,
        artist_id=_ref(credit.id),
        anv=credit.anv,
        join=credit.join,
        role=credit.role,
        tracks=credit.tracks,
        is_extra=is_extra,
    )


def _quantity(value: str | int | None) -> int | None:
    """Read a typed quantity; ``isdecimal`` refuses ``²``, which ``isdigit`` lets through."""
    raw = str(value)
    if not raw.isdecimal() or len(raw) > len(str(_MAX_INTEGER)) or int(raw) > _MAX_INTEGER:
        return None
    return int(raw)


def _format(fmt: FormatSchema) -> ReleaseFormat:
    return ReleaseFormat(
        name=fmt.name, qty=_quantity(fmt.qty), text=fmt.text, descriptions=tuple(fmt.descriptions)
    )


def _tracks(tracks: list[TrackSchema]) -> list[ReleaseTrack]:
    """Flatten ``index`` tracks' sub-tracks in place, keeping the order they print in."""
    flat: list[ReleaseTrack] = []
    for track in tracks:
        flat.append(
            ReleaseTrack(
                title=track.title,
                position=track.position,
                type=track.type_,
                duration=track.duration,
            )
        )
        flat.extend(_tracks(track.sub_tracks))
    return flat


def release(schema: ReleaseSchema) -> DiscogsRelease:
    return DiscogsRelease(
        id=schema.id,
        title=schema.title,
        master_id=_ref(schema.master_id),
        country=schema.country,
        released=schema.released,
        year=_year(schema.year),
        status=schema.status,
        data_quality=schema.data_quality,
        artists=(
            *(_credit(c, is_extra=False) for c in schema.artists),
            *(_credit(c, is_extra=True) for c in schema.extraartists),
        ),
        labels=tuple(
            ReleaseLabel(name=lb.name, label_id=_ref(lb.id), catno=lb.catno) for lb in schema.labels
        ),
        formats=tuple(_format(f) for f in schema.formats),
        identifiers=tuple(
            ReleaseIdentifier(type=i.type, value=i.value, description=i.description)
            for i in schema.identifiers
        ),
        tracks=tuple(_tracks(schema.tracklist)),
    )


def artist_listing(schema: ArtistReleasesSchema) -> ListingPage:
    """Split an artist listing: ``master`` items are masters, never editions."""
    releases: list[ListedRelease] = []
    masters: list[ListedMaster] = []
    for item in schema.releases:
        if item.type == "master":
            masters.append(
                ListedMaster(
                    id=item.id,
                    title=item.title,
                    year=_year(item.year),
                    main_release_id=_ref(item.main_release),
                    role=item.role,
                )
            )
        elif item.type == "release":
            releases.append(
                ListedRelease(id=item.id, title=item.title, year=_year(item.year), role=item.role)
            )
    return _page(schema.pagination.page, schema.pagination.pages, releases, masters)


def label_listing(schema: LabelReleasesSchema) -> ListingPage:
    releases = [
        ListedRelease(id=item.id, title=item.title, year=_year(item.year))
        for item in schema.releases
    ]
    return _page(schema.pagination.page, schema.pagination.pages, releases, [])


def versions_listing(schema: VersionsSchema) -> ListingPage:
    releases = [
        ListedRelease(id=v.id, title=v.title, year=_released_year(v.released))
        for v in schema.versions
    ]
    return _page(schema.pagination.page, schema.pagination.pages, releases, [])


def _released_year(released: str) -> int | None:
    head = released[:_YEAR_DIGITS]
    return int(head) if head.isdecimal() and int(head) else None


def _page(
    page: int, pages: int, releases: list[ListedRelease], masters: list[ListedMaster]
) -> ListingPage:
    return ListingPage(
        page=page, total_pages=pages, releases=tuple(releases), masters=tuple(masters)
    )
