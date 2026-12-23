"""Pure decisions about Bandcamp search results: which to follow, and how to keep them."""

import re
from collections.abc import Callable, Sequence
from typing import Any, Final

from uyecat.domain.bandcamp import BandcampEntityType, BandcampSearchHit
from uyecat.domain.normalization import normalize_name

# The task param that caches the hits of an artist search, as `search_hit_dict` writes them.
ARTIST_RELEASES_PARAM: Final = "artist_releases"

_BRACKETED_FEATURING: Final = re.compile(
    r"[(\[]\s*((?:feat\.?|ft\.?|featuring)\s[^()\[\]]*)[)\]]", re.IGNORECASE
)
# Words split a credit only between two names, so the "X" of "Malcolm X & Friend" stays part
# of the name.
_CREDIT_SEPARATOR: Final = re.compile(
    r"[,;/+&\u00d7|]"
    r"|(?<=\s)(?:and|x|vs\.?|with|feat\.?|ft\.?|featuring)(?=\s+[^\s,;/+&\u00d7|])",
    re.IGNORECASE,
)


def _is_word_run(part: Sequence[str], whole: Sequence[str]) -> bool:
    """Whether *part* is a non-empty contiguous run of *whole*."""
    size = len(part)
    return bool(size) and any(
        whole[start : start + size] == part for start in range(len(whole) - size + 1)
    )


def _credited_names(credit: str) -> list[str]:
    unbracketed = _BRACKETED_FEATURING.sub(r" \1 ", credit)
    keys = (normalize_name(part) for part in _CREDIT_SEPARATOR.split(unbracketed))
    return [key for key in keys if key]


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
        if candidate == key or (
            contains
            and (
                _is_word_run(key.split(), candidate.split())
                or _is_word_run(candidate.split(), key.split())
            )
        ):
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
    if normalize_name(hit.account_name) == key:
        return "main"
    if _is_word_run(_credited_names(name), _credited_names(hit.account_name)):
        return "collaboration"
    titles = (hit.name, hit.album_name)
    if any(_is_word_run(key.split(), normalize_name(title).split()) for title in titles):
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
        or (
            entity_kind is BandcampEntityType.track
            and (hit.album_id is not None or bool(hit.album_name))
        )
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
