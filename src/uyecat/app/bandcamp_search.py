"""Pure decisions about Bandcamp search results: which to follow, and how to keep them."""

from collections.abc import Callable, Sequence
from typing import Any

from uyecat.domain.bandcamp import BandcampEntityType, BandcampSearchHit
from uyecat.domain.normalization import normalize_name


def pick_account(
    name: str, hits: Sequence[BandcampSearchHit], *, prefer_label: bool, exact: bool = False
) -> BandcampSearchHit | None:
    """Choose the account hit that carries *name*, or none: a stranger is never collected.

    An equal name beats a containing one; among equals, the kind asked for is preferred but
    not required, as a real label may not be flagged as one.
    """
    key = normalize_name(name)
    # A name such as "!!!" normalizes to nothing, so it can only be compared as typed.
    fold: Callable[[str], str] = normalize_name if key else lambda raw: raw.strip().casefold()
    contains = bool(key) and not exact
    key = key or fold(name)
    ranked: list[tuple[tuple[bool, bool], BandcampSearchHit]] = []
    for hit in hits:
        candidate = fold(hit.name)
        if hit.kind is not BandcampEntityType.account or not candidate:
            continue
        if candidate == key or (contains and (key in candidate or candidate in key)):
            ranked.append(((candidate != key, hit.is_label is not prefer_label), hit))
    return min(ranked, key=lambda item: item[0])[1] if ranked else None


def search_hit_dict(hit: BandcampSearchHit) -> dict[str, Any]:
    return {
        "kind": hit.kind.value,
        "id": hit.id,
        "name": hit.name,
        "url": hit.url,
        "account_id": hit.account_id,
        "account_name": hit.account_name,
        "album_id": hit.album_id,
        "album_name": hit.album_name,
        "is_label": hit.is_label,
        "location": hit.location,
    }


def search_hit_from_dict(raw: object) -> BandcampSearchHit | None:
    if not isinstance(raw, dict):
        return None
    try:
        kind = BandcampEntityType(str(raw["kind"]))
        hit_id = int(raw["id"])
    except (KeyError, ValueError, TypeError):
        return None
    account_id = raw.get("account_id")
    album_id = raw.get("album_id")
    return BandcampSearchHit(
        kind=kind,
        id=hit_id,
        name=str(raw.get("name") or ""),
        url=str(raw.get("url") or ""),
        account_id=int(account_id) if isinstance(account_id, int) else None,
        account_name=str(raw.get("account_name") or ""),
        album_id=int(album_id) if isinstance(album_id, int) else None,
        album_name=str(raw.get("album_name") or ""),
        is_label=bool(raw.get("is_label")),
        location=str(raw.get("location") or ""),
    )


def artist_match(name: str, hit: BandcampSearchHit) -> str | None:
    """Classify how a search hit names the artist: main, collaboration or feature."""
    key = normalize_name(name)
    if not key:
        return None
    account = normalize_name(hit.account_name)
    if account == key:
        return "main"
    if account and key in account:
        return "collaboration"
    title = normalize_name(f"{hit.name} {hit.album_name}")
    if key in title:
        return "feature"
    return None


def external_hit(
    name: str,
    entity_kind: BandcampEntityType,
    hit: BandcampSearchHit,
    own_account_id: int,
    *,
    strict: bool,
    with_features: bool,
) -> bool:
    if (
        hit.kind is not entity_kind
        or (entity_kind is BandcampEntityType.track and hit.album_id is not None)
        or hit.account_id == own_account_id
        or not hit.url
    ):
        return False
    match = artist_match(name, hit)
    allowed = (
        ("main",)
        if strict
        else ("main", "collaboration", "feature")
        if with_features
        else ("main", "collaboration")
    )
    return match in allowed
