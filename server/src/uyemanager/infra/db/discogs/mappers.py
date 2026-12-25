"""Domain <-> row conversion for the Discogs repository."""

from datetime import datetime
from typing import Any

from uyecat.domain.discogs import (
    DiscogsArtist,
    DiscogsLabel,
    DiscogsMaster,
    DiscogsRelease,
    ReleaseArtist,
    ReleaseFormat,
    ReleaseIdentifier,
    ReleaseLabel,
    ReleaseTrack,
)
from uyemanager.domain.barcodes import (
    normalize_barcode,
)
from uyemanager.infra.db.discogs import (
    models,
)

_MAX_CLOCK_PARTS = 3
# Keeps the longest one, hours, within the integer column; people type durations by hand.
_MAX_CLOCK_DIGITS = 5


def ref(entity_id: int | None) -> int | None:
    """Discogs uses id 0, or none at all, for credits that point at no entity."""
    return entity_id or None


def duration_seconds(text: str) -> int | None:
    """``"3:45"`` -> 225, ``"1:02:03"`` -> 3723; ``None`` when it is no plausible clock."""
    parts = text.strip().split(":")
    if len(parts) > _MAX_CLOCK_PARTS or not all(
        part.isdecimal() and len(part) <= _MAX_CLOCK_DIGITS for part in parts
    ):
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds


def barcode_for(identifier: ReleaseIdentifier) -> str | None:
    if identifier.type.strip().casefold() != "barcode":
        return None
    return normalize_barcode(identifier.value)


def artist_row(artist: DiscogsArtist, now: datetime) -> dict[str, Any]:
    return {
        "id": artist.id,
        "name": artist.name,
        "real_name": artist.real_name,
        "profile": artist.profile,
        "data_quality": artist.data_quality,
        "is_stub": False,
        "fetched_at": artist.fetched_at or now,
    }


def label_row(label: DiscogsLabel, now: datetime) -> dict[str, Any]:
    parent = ref(label.parent_label_id)
    return {
        "id": label.id,
        "name": label.name,
        "profile": label.profile,
        "contact_info": label.contact_info,
        "data_quality": label.data_quality,
        "parent_label_id": parent if parent != label.id else None,
        "is_stub": False,
        "fetched_at": label.fetched_at or now,
    }


def master_row(master: DiscogsMaster, now: datetime) -> dict[str, Any]:
    return {
        "id": master.id,
        "title": master.title,
        "year": master.year,
        "main_release_id": ref(master.main_release_id),
        "data_quality": master.data_quality,
        "is_stub": False,
        "fetched_at": master.fetched_at or now,
    }


def release_row(release: DiscogsRelease, now: datetime) -> dict[str, Any]:
    return {
        "id": release.id,
        "master_id": ref(release.master_id),
        "title": release.title,
        "country": release.country,
        "released": release.released,
        "year": release.year,
        "status": release.status,
        "data_quality": release.data_quality,
        "is_stub": False,
        "fetched_at": release.fetched_at or now,
    }


def artist_rows(release_id: int, artists: tuple[ReleaseArtist, ...]) -> list[dict[str, Any]]:
    return [
        {
            "release_id": release_id,
            "position": position,
            "artist_id": ref(a.artist_id),
            "name": a.name,
            "anv": a.anv,
            "join": a.join,
            "role": a.role,
            "tracks": a.tracks,
            "is_extra": a.is_extra,
        }
        for position, a in enumerate(artists)
    ]


def label_rows(release_id: int, labels: tuple[ReleaseLabel, ...]) -> list[dict[str, Any]]:
    return [
        {
            "release_id": release_id,
            "position": position,
            "label_id": ref(label.label_id),
            "name": label.name,
            "catno": label.catno,
        }
        for position, label in enumerate(labels)
    ]


def format_rows(release_id: int, formats: tuple[ReleaseFormat, ...]) -> list[dict[str, Any]]:
    return [
        {
            "release_id": release_id,
            "position": position,
            "name": f.name,
            "qty": f.qty,
            "text": f.text,
            "descriptions": list(f.descriptions),
        }
        for position, f in enumerate(formats)
    ]


def identifier_rows(
    release_id: int, identifiers: tuple[ReleaseIdentifier, ...]
) -> list[dict[str, Any]]:
    return [
        {
            "release_id": release_id,
            "position": position,
            "type": i.type,
            "value": i.value,
            "description": i.description,
            "barcode_normalized": barcode_for(i),
        }
        for position, i in enumerate(identifiers)
    ]


def track_rows(release_id: int, tracks: tuple[ReleaseTrack, ...]) -> list[dict[str, Any]]:
    return [
        {
            "release_id": release_id,
            "sequence": sequence,
            "position": t.position,
            "type": t.type,
            "title": t.title,
            "duration": t.duration,
            "duration_seconds": duration_seconds(t.duration),
        }
        for sequence, t in enumerate(tracks)
    ]


def artist_from(row: models.DiscogsArtistRow) -> DiscogsArtist:
    return DiscogsArtist(
        id=row.id,
        name=row.name,
        real_name=row.real_name,
        profile=row.profile,
        data_quality=row.data_quality,
        is_stub=row.is_stub,
        fetched_at=row.fetched_at,
    )


def label_from(row: models.DiscogsLabelRow, parent_name: str = "") -> DiscogsLabel:
    return DiscogsLabel(
        id=row.id,
        name=row.name,
        profile=row.profile,
        contact_info=row.contact_info,
        data_quality=row.data_quality,
        parent_label_id=row.parent_label_id,
        parent_label_name=parent_name,
        is_stub=row.is_stub,
        fetched_at=row.fetched_at,
    )


def master_from(row: models.DiscogsMasterRow) -> DiscogsMaster:
    return DiscogsMaster(
        id=row.id,
        title=row.title,
        year=row.year,
        main_release_id=row.main_release_id,
        data_quality=row.data_quality,
        is_stub=row.is_stub,
        fetched_at=row.fetched_at,
    )
