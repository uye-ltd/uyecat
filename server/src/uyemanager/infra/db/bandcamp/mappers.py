"""Domain <-> row conversion for the Bandcamp repository."""

from datetime import datetime
from typing import Any

from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampItemType,
    BandcampRelease,
    BandcampTrack,
    ListedRelease,
)
from uyemanager.domain.barcodes import (
    normalize_barcode,
)
from uyemanager.infra.db.bandcamp import (
    models,
)


def account_row(account: BandcampAccount, now: datetime) -> dict[str, Any]:
    return {
        "id": account.id,
        "is_label": account.is_label,
        "host": account.host,
        "name": account.name,
        "location": account.location,
        "is_stub": False,
        "fetched_at": account.fetched_at or now,
    }


def release_row(release: BandcampRelease, now: datetime) -> dict[str, Any]:
    return {
        "item_type": release.item_type.value,
        "id": release.id,
        "account_id": release.account_id,
        "title": release.title,
        "artist": release.artist,
        "release_date": release.release_date,
        "upc": release.upc,
        "upc_normalized": normalize_barcode(release.upc),
        "label": release.label,
        "art_id": release.art_id,
        "url": release.url,
        "is_stub": False,
        "fetched_at": release.fetched_at or now,
        # A freshly fetched release carries none; a replay passes on the stored one.
        "gone_at": release.gone_at,
        "is_feature": release.is_feature,
    }


def track_rows(release: BandcampRelease) -> list[dict[str, Any]]:
    return [
        {
            "item_type": release.item_type.value,
            "release_id": release.id,
            "sequence": sequence,
            "track_id": track.id,
            "number": track.number,
            "title": track.title,
            "artist": track.artist,
            "isrc": track.isrc,
            "duration_seconds": track.duration_seconds,
        }
        for sequence, track in enumerate(release.tracks)
    ]


def tag_rows(release: BandcampRelease) -> list[dict[str, Any]]:
    return [
        {
            "item_type": release.item_type.value,
            "release_id": release.id,
            "position": position,
            "tag": tag,
        }
        for position, tag in enumerate(release.tags)
    ]


def account_from(row: models.BandcampAccountRow) -> BandcampAccount:
    return BandcampAccount(
        id=row.id,
        is_label=row.is_label,
        host=row.host,
        name=row.name,
        location=row.location,
        is_stub=row.is_stub,
        fetched_at=row.fetched_at,
    )


def track_from(row: models.BandcampTrackRow) -> BandcampTrack:
    return BandcampTrack(
        title=row.title,
        id=row.track_id,
        number=row.number,
        artist=row.artist,
        isrc=row.isrc,
        duration_seconds=row.duration_seconds,
    )


def release_from(
    row: models.BandcampReleaseRow,
    tracks: list[models.BandcampTrackRow],
    tags: list[models.BandcampReleaseTagRow],
) -> BandcampRelease:
    return BandcampRelease(
        item_type=BandcampItemType(row.item_type),
        id=row.id,
        account_id=row.account_id,
        title=row.title,
        artist=row.artist,
        release_date=row.release_date,
        upc=row.upc,
        label=row.label,
        art_id=row.art_id,
        url=row.url,
        tags=tuple(t.tag for t in tags),
        tracks=tuple(track_from(t) for t in tracks),
        is_stub=row.is_stub,
        fetched_at=row.fetched_at,
        is_feature=row.is_feature,
        gone_at=row.gone_at,
    )


def listed_from(row: models.BandcampReleaseRow) -> ListedRelease:
    return ListedRelease(
        item_type=BandcampItemType(row.item_type),
        id=row.id,
        url=row.url,
        title=row.title,
        artist=row.artist,
        account_id=row.account_id,
    )
