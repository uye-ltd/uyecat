"""Translate between domain entities and table row dictionaries."""

from datetime import datetime
from typing import Any

from uyecat.domain.models import (
    Album,
    AlbumTrackLink,
    Artist,
    Image,
    Playlist,
    RawPayload,
    ScrapeTask,
    SourceId,
    TaskKind,
    TaskSource,
    Track,
)
from uyemanager.infra.db.models import (
    ArtistRow,
    TaskRow,
)


def artist_row(artist: Artist, internal_id: int, fetched_at: datetime) -> dict[str, Any]:
    return {
        "id": internal_id,
        "name": artist.name,
        "popularity": artist.popularity,
        "followers_total": artist.followers_total,
        "is_stub": False,
        "fetched_at": artist.fetched_at or fetched_at,
    }


def artist_credit_row(name: str, internal_id: int) -> dict[str, Any]:
    return {"id": internal_id, "name": name, "is_stub": True}


def image_rows(owner_key: str, owner_id: int, images: tuple[Image, ...]) -> list[dict[str, Any]]:
    return [
        {
            owner_key: owner_id,
            "url": image.url,
            "width": image.width,
            "height": image.height,
            "position": position,
        }
        for position, image in enumerate(images)
    ]


def album_row(album: Album, internal_id: int, fetched_at: datetime) -> dict[str, Any]:
    return {
        "id": internal_id,
        "name": album.name,
        "album_type": album.album_type,
        "total_tracks": album.total_tracks,
        "release_date_raw": album.release_date_raw,
        "release_date": album.release_date,
        "release_date_precision": album.release_date_precision,
        "label": album.label,
        "popularity": album.popularity,
        "restriction_reason": album.restriction_reason,
        "isrc": album.external_ids.isrc,
        "ean": album.external_ids.ean,
        "upc": album.external_ids.upc,
        "fetched_at": album.fetched_at or fetched_at,
    }


def album_stub_row(album: Album, internal_id: int, fetched_at: datetime) -> dict[str, Any]:
    """Only the columns a simplified album actually knows.

    ``_upsert`` builds its SET clause from these keys, so ``label``, ``popularity`` and the
    external ids are left alone rather than nulled out on an album fetched in full.
    """
    return {
        "id": internal_id,
        "name": album.name,
        "album_type": album.album_type,
        "total_tracks": album.total_tracks,
        "release_date_raw": album.release_date_raw,
        "release_date": album.release_date,
        "release_date_precision": album.release_date_precision,
        "restriction_reason": album.restriction_reason,
        "fetched_at": album.fetched_at or fetched_at,
    }


def track_row(
    track: Track, internal_id: int, album_id: int, fetched_at: datetime
) -> dict[str, Any]:
    row = {
        "id": internal_id,
        "album_id": album_id,
        "name": track.name,
        "disc_number": track.disc_number,
        "track_number": track.track_number,
        "duration_ms": track.duration_ms,
        "explicit": track.explicit,
        "is_local": track.is_local,
        "is_playable": track.is_playable,
        "restriction_reason": track.restriction_reason,
        "popularity": track.popularity,
        "preview_url": track.preview_url,
        "isrc": track.external_ids.isrc,
        "ean": track.external_ids.ean,
        "upc": track.external_ids.upc,
        "linked_from_id": track.linked_from_id,
        "fetched_at": track.fetched_at or fetched_at,
    }

    required = {"id", "album_id", "fetched_at"}
    return {
        k: v
        for k, v in row.items()
        if track.present_fields is None or k in required or k in track.present_fields
    }


def album_track_row(link: AlbumTrackLink, album_id: int, track_id: int) -> dict[str, Any]:
    numbers = {"disc_number": link.disc_number, "track_number": link.track_number}
    return {"album_id": album_id, "track_id": track_id} | {
        name: number for name, number in numbers.items() if number is not None
    }


def playlist_row(playlist: Playlist, internal_id: int, fetched_at: datetime) -> dict[str, Any]:
    return {
        "id": internal_id,
        "name": playlist.name,
        "description": playlist.description,
        "owner_id": playlist.owner_id,
        "owner_name": playlist.owner_name,
        "public": playlist.public,
        "collaborative": playlist.collaborative,
        "snapshot_id": playlist.snapshot_id,
        "total_tracks": playlist.total_tracks,
        "fetched_at": playlist.fetched_at or fetched_at,
    }


def raw_payload_row(payload: RawPayload, entity_id: int) -> dict[str, Any]:
    return {
        "entity_type": payload.entity_type,
        "source": payload.entity_source_id.source,
        "entity_id": entity_id,
        "endpoint": payload.endpoint,
        "payload": payload.payload,
        "fetched_at": payload.fetched_at,
    }


def task_row(task: ScrapeTask) -> dict[str, Any]:
    return {
        "id": task.id,
        "source": task.source.value,
        "kind": task.kind.value,
        "target": task.target,
        "params": dict(task.params),
        "parent_id": task.parent_id,
        "status": task.status,
        "started_at": task.started_at,
        "finished_at": task.finished_at,
        "counters": dict(task.counters),
        "attempt_counters": dict(task.attempt_counters),
        "error": task.error,
    }


def to_artist(
    row: ArtistRow,
    source_id: SourceId,
    genres: tuple[str, ...],
    images: tuple[Image, ...],
) -> Artist:
    return Artist(
        source_id=source_id,
        name=row.name,
        id=row.id,
        is_stub=row.is_stub,
        popularity=row.popularity,
        followers_total=row.followers_total,
        genres=genres,
        images=images,
    )


def to_task(row: TaskRow) -> ScrapeTask:
    return ScrapeTask(
        id=row.id,
        source=TaskSource(row.source),
        kind=TaskKind(row.kind),
        status=row.status,
        started_at=row.started_at,
        target=row.target,
        params=dict(row.params),
        parent_id=row.parent_id,
        finished_at=row.finished_at,
        counters=dict(row.counters),
        attempt_counters=dict(row.attempt_counters),
        error=row.error,
    )
