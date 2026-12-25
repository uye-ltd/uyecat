"""Source keys as a person writes them: ``source:key``. Pure.

The forms of ``key`` are listed in ``domain/catalog.py``. Only the first colon separates: a key
may contain colons and spaces of its own (``bandcamp:name:some label``).
"""

import re
from typing import Final

from uyecat.domain.errors import (
    InvalidSourceKeyError,
)
from uyecat.domain.labels import (
    normalize_label,
)
from uyecat.domain.normalization import (
    normalize_artist,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    SourceKey,
)

# No leading zeros, and never more than a bigint holds.
_ID = r"[1-9][0-9]{0,17}"
_NUMBER = ("ID", re.compile(_ID))
_SPOTIFY_ID = ("ID", re.compile(r"[A-Za-z0-9]+"))
_BANDCAMP_ITEM = ("album:ID or track:ID", re.compile(rf"(?:album|track):{_ID}"))

_FORMS: Final[dict[tuple[CatalogKind, CatalogSource], tuple[str, re.Pattern[str]]]] = {
    (CatalogKind.artist, CatalogSource.spotify): _SPOTIFY_ID,
    (CatalogKind.artist, CatalogSource.discogs): _NUMBER,
    (CatalogKind.artist, CatalogSource.bandcamp): ("ACCOUNT_ID:NAME", re.compile(rf"{_ID}:.+")),
    (CatalogKind.label, CatalogSource.spotify): ("LABEL TEXT", re.compile(r".+")),
    (CatalogKind.label, CatalogSource.discogs): _NUMBER,
    (CatalogKind.label, CatalogSource.bandcamp): (
        "account:ID or name:LABEL TEXT",
        re.compile(rf"account:{_ID}|name:.+"),
    ),
    (CatalogKind.group, CatalogSource.spotify): _SPOTIFY_ID,
    (CatalogKind.group, CatalogSource.discogs): (
        "master:ID, or release:ID for a release without a master",
        re.compile(rf"(?:master|release):{_ID}"),
    ),
    (CatalogKind.group, CatalogSource.bandcamp): _BANDCAMP_ITEM,
    (CatalogKind.release, CatalogSource.spotify): _SPOTIFY_ID,
    (CatalogKind.release, CatalogSource.discogs): _NUMBER,
    (CatalogKind.release, CatalogSource.bandcamp): _BANDCAMP_ITEM,
}


def key_form(kind: CatalogKind, source: CatalogSource) -> str:
    """Describe how a key of this kind is written, for error messages."""
    return f"{source.value}:{_FORMS[kind, source][0]}"


def parse_source_key(kind: CatalogKind, text: str) -> SourceKey:
    """Read ``source:key``.

    Raises:
        InvalidSourceKeyError: the source is unknown, or has no such keys for this kind.
    """
    name, colon, key = text.strip().partition(":")
    key = key.strip()
    try:
        source = CatalogSource(name.strip().casefold())
    except ValueError:
        source = None
    if source is None or not colon:
        known = ", ".join(s.value for s in CatalogSource)
        raise InvalidSourceKeyError(
            f"{text!r} is not a source key: write source:key, where source is one of {known}"
        )
    form, pattern = _FORMS[kind, source]
    if not pattern.fullmatch(key):
        raise InvalidSourceKeyError(
            f"{text!r} is not a {source.value} {kind.value} key: expected {source.value}:{form}"
        )
    return SourceKey(source, key)


def format_source_key(key: SourceKey) -> str:
    return f"{key.source.value}:{key.key}"


def spellings(kind: CatalogKind, key: SourceKey) -> tuple[SourceKey, ...]:
    """Return the keys *key* may stand for, most literal first.

    Keys made of a name hold its normalized form, while a person may type the name itself.
    The literal text comes first because normalizing is not idempotent ("The The X").
    """
    folded = key.key
    if kind is CatalogKind.label and key.source is CatalogSource.spotify:
        folded = normalize_label(key.key)
    elif kind is CatalogKind.label and key.key.startswith("name:"):
        folded = f"name:{normalize_label(key.key.removeprefix('name:'))}"
    elif kind is CatalogKind.artist and key.source is CatalogSource.bandcamp:
        account, _, name = key.key.partition(":")
        folded = f"{account}:{normalize_artist(name)}"
    return (key,) if folded in {key.key, ""} else (key, key._replace(key=folded))


def source_url(kind: CatalogKind, key: SourceKey) -> str | None:
    """Build the page of an entity from its key alone, where the source allows that."""
    if key.source is CatalogSource.discogs:
        path = key.key.replace(":", "/") if kind is CatalogKind.group else f"{kind}/{key.key}"
        return f"https://www.discogs.com/{path}"
    if key.source is CatalogSource.spotify and kind is not CatalogKind.label:
        path = "artist" if kind is CatalogKind.artist else "album"
        return f"https://open.spotify.com/{path}/{key.key}"
    return None
