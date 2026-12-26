"""Bandcamp HTML documents -> domain entities.

Bandcamp renders the same JSON that drives the page into a few data attributes
(``data-tralbum``, ``data-band``, ``data-client-items``, ``data-embed``) and embeds a
JSON-LD block for search engines.  The parser reads those plus the small amounts of text
that only appear in markup (tags, location, the title of a listed release).  It never
assumes that every field is present: live pages omit optional fields and sometimes change
which representation carries one, so every lookup falls back to the next available source.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import date
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampDocument,
    BandcampEntityType,
    BandcampItemType,
    BandcampListingPage,
    BandcampRelease,
    BandcampSearchHit,
    BandcampSearchPage,
    BandcampTrack,
    ListedRelease,
)
from uyecat.domain.errors import (
    BandcampParseError,
)

_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_ITEM_ID = re.compile(r"^(album|track|a|t)-(\d+)$")
_DURATION_COLON = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{1,2}(?:\.\d+)?)$")
# Bandcamp writes ``P00H01M05S``, without the ``T`` the standard asks for.
_DURATION_ISO = re.compile(r"^PT?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$")
_ITEM_TYPES = {"a": BandcampItemType.album, "t": BandcampItemType.track}


@dataclass(slots=True)
class _ListingItem:
    raw_id: str
    tag: str
    band_id: int | None = None
    url: str = ""
    title: str = ""
    artist: str = ""


@dataclass(frozen=True, slots=True)
class _Link:
    href: str
    is_anchor: bool = False


@dataclass(slots=True)
class _PageData:
    tralbums: list[str] = field(default_factory=list)
    bands: list[str] = field(default_factory=list)
    client_items: list[str] = field(default_factory=list)
    embeds: list[str] = field(default_factory=list)
    json_ld: list[str] = field(default_factory=list)
    meta: dict[str, str] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    page_title: str = ""
    items: list[_ListingItem] = field(default_factory=list)
    links: list[_Link] = field(default_factory=list)
    band_id_attr: int | None = None


class _BandcampHtmlScanner(HTMLParser):
    """Collect the handful of attributes, scripts and text spans Bandcamp uses."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.data = _PageData()
        self._script_parts: list[str] | None = None
        self._title_parts: list[str] | None = None
        self._tag_parts: list[str] | None = None
        self._tag_depth = 0
        self._location_parts: list[str] | None = None
        self._location_depth = 0
        self._current_item: _ListingItem | None = None
        self._item_title_parts: list[str] | None = None
        self._item_title_depth = 0
        self._item_artist_parts: list[str] | None = None
        self._item_artist_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        values = {name.lower(): value for name, value in attrs}
        classes = frozenset((values.get("class") or "").split())

        self._collect_attributes(values)
        self._collect_link(tag, values)
        self._start_item(tag, values)
        self._advance_captures(tag, classes)
        if tag == "title" and self._title_parts is None:
            self._title_parts = []
        if tag == "script" and (values.get("type") or "").lower() == "application/ld+json":
            self._script_parts = []

    def _advance_captures(self, tag: str, classes: frozenset[str]) -> None:
        self._advance_tag_capture(tag, classes)
        self._advance_location_capture(tag, classes)
        self._advance_item_captures(tag, classes)

    def _advance_tag_capture(self, tag: str, classes: frozenset[str]) -> None:
        if self._tag_parts is not None and tag not in _VOID_TAGS:
            self._tag_depth += 1
        if tag == "a" and "tag" in classes and self._tag_parts is None:
            self._tag_parts = []
            self._tag_depth = 1

    def _advance_location_capture(self, tag: str, classes: frozenset[str]) -> None:
        if self._location_parts is not None and tag not in _VOID_TAGS:
            self._location_depth += 1
        if "location" in classes and self._location_parts is None:
            self._location_parts = []
            self._location_depth = 1

    def _advance_item_captures(self, tag: str, classes: frozenset[str]) -> None:
        if self._item_artist_parts is not None and tag not in _VOID_TAGS:
            self._item_artist_depth += 1
        if (
            self._current_item is not None
            and "artist-override" in classes
            and self._item_artist_parts is None
        ):
            self._item_artist_parts = []
            self._item_artist_depth = 1
        if self._item_title_parts is not None and tag not in _VOID_TAGS:
            self._item_title_depth += 1
        if (
            self._current_item is not None
            and tag == "p"
            and "title" in classes
            and self._item_title_parts is None
        ):
            self._item_title_parts = []
            self._item_title_depth = 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # A self-closing tag has no body, so none of the capture buffers should stay open.
        self.handle_starttag(tag, attrs)
        self._close_captures(tag.lower())

    def handle_endtag(self, tag: str) -> None:
        self._close_captures(tag.lower())

    def handle_data(self, data: str) -> None:
        if self._script_parts is not None:
            self._script_parts.append(data)
        if self._title_parts is not None:
            self._title_parts.append(data)
        if self._tag_parts is not None:
            self._tag_parts.append(data)
        if self._location_parts is not None:
            self._location_parts.append(data)
        if self._item_artist_parts is not None:
            self._item_artist_parts.append(data)
        elif self._item_title_parts is not None:
            self._item_title_parts.append(data)

    def _collect_attributes(self, values: dict[str, str | None]) -> None:
        data = self.data
        for name, target in (
            ("data-tralbum", data.tralbums),
            ("data-band", data.bands),
            ("data-client-items", data.client_items),
            ("data-embed", data.embeds),
        ):
            value = values.get(name)
            if value and value.strip():
                target.append(value)
        # A grid item's ``data-band-id`` is its artist's, on a label's page not the account's.
        if data.band_id_attr is None and "data-item-id" not in values:
            data.band_id_attr = _as_int(values.get("data-band-id"))
        property_name = (values.get("property") or values.get("name") or "").lower()
        content = values.get("content")
        if property_name and content is not None:
            data.meta.setdefault(property_name, content)

    def _collect_link(self, tag: str, values: dict[str, str | None]) -> None:
        if tag not in ("a", "link"):
            return
        href = (values.get("href") or "").strip()
        if not href:
            return
        self.data.links.append(_Link(href=href, is_anchor=tag == "a"))

    def _start_item(self, tag: str, values: dict[str, str | None]) -> None:
        raw_id = values.get("data-item-id")
        own_url = _clean(values.get("href") or values.get("data-url"))
        if raw_id and raw_id.strip():
            item = _ListingItem(
                raw_id=raw_id.strip(),
                tag=tag,
                band_id=_as_int(values.get("data-band-id")),
                url=own_url,
            )
            self.data.items.append(item)
            self._current_item = item
        elif self._current_item is not None and not self._current_item.url and own_url:
            self._current_item.url = own_url

    def _close_captures(self, tag: str) -> None:
        if tag not in _VOID_TAGS:
            self._close_tag_capture()
            self._close_location_capture()
            self._close_item_artist_capture()
            self._close_item_title_capture()
        if tag == "title" and self._title_parts is not None:
            self.data.page_title = _clean("".join(self._title_parts))
            self._title_parts = None
        if tag == "script" and self._script_parts is not None:
            text = "".join(self._script_parts).strip()
            if text:
                self.data.json_ld.append(text)
            self._script_parts = None
        if (
            self._current_item is not None
            and tag == self._current_item.tag
            and tag not in _VOID_TAGS
        ):
            self._current_item = None

    def _close_tag_capture(self) -> None:
        if self._tag_parts is None:
            return
        self._tag_depth -= 1
        if self._tag_depth <= 0:
            text = _clean("".join(self._tag_parts))
            if text:
                self.data.tags.append(text)
            self._tag_parts = None

    def _close_location_capture(self) -> None:
        if self._location_parts is None:
            return
        self._location_depth -= 1
        if self._location_depth <= 0:
            text = _clean("".join(self._location_parts))
            if text:
                self.data.locations.append(text)
            self._location_parts = None

    def _close_item_artist_capture(self) -> None:
        if self._item_artist_parts is None:
            return
        self._item_artist_depth -= 1
        if self._item_artist_depth <= 0:
            text = _clean("".join(self._item_artist_parts))
            if self._current_item is not None:
                self._current_item.artist = text
            self._item_artist_parts = None

    def _close_item_title_capture(self) -> None:
        if self._item_title_parts is None:
            return
        self._item_title_depth -= 1
        if self._item_title_depth <= 0:
            text = _clean("".join(self._item_title_parts))
            if self._current_item is not None:
                self._current_item.title = text
            self._item_title_parts = None


@dataclass(slots=True)
class _SearchResultItem:
    raw_search: str = ""
    item_type: str = ""
    heading: str = ""
    subhead: str = ""
    item_url: str = ""
    heading_href: str = ""


_SEARCH_FIELDS = {
    "itemtype": "item_type",
    "heading": "heading",
    "subhead": "subhead",
    "itemurl": "item_url",
}


class _SearchHtmlScanner(HTMLParser):
    """Collect the result blocks and page numbers of Bandcamp's HTML search page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.has_results = False
        self.items: list[_SearchResultItem] = []
        self.page_numbers: list[int] = []
        self._current: _SearchResultItem | None = None
        self._depth = 0
        self._field: str | None = None
        self._field_parts: list[str] = []
        self._field_depth = 0
        self._page_parts: list[str] | None = None
        self._page_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        values = {name.lower(): value for name, value in attrs}
        classes = frozenset((values.get("class") or "").split())
        created = False
        self.has_results |= "results" in classes
        if tag == "li" and "searchresult" in classes:
            self._current = _SearchResultItem(raw_search=(values.get("data-search") or "").strip())
            self.items.append(self._current)
            self._depth = 0
            created = True
        if self._current is not None and not created:
            if tag not in _VOID_TAGS:
                self._depth += 1
            if tag == "a" and self._field == "heading" and not self._current.heading_href:
                self._current.heading_href = (values.get("href") or "").strip()
            if self._field is None:
                field = next((name for css, name in _SEARCH_FIELDS.items() if css in classes), None)
                if field is not None:
                    self._field = field
                    self._field_parts = []
                    self._field_depth = 1
            elif tag not in _VOID_TAGS:
                self._field_depth += 1
        if self._page_parts is None and "pagenum" in classes and tag in ("span", "a"):
            self._page_parts = []
            self._page_depth = 1
        elif self._page_parts is not None and tag not in _VOID_TAGS:
            self._page_depth += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _VOID_TAGS:
            return
        if self._field is not None:
            self._field_depth -= 1
            if self._field_depth <= 0:
                self._finish_field()
        if self._page_parts is not None:
            self._page_depth -= 1
            if self._page_depth <= 0:
                number = _as_int(_clean("".join(self._page_parts)))
                if number is not None:
                    self.page_numbers.append(number)
                self._page_parts = None
        if self._current is not None:
            if self._depth <= 0 and tag == "li":
                self._current = None
            else:
                self._depth -= 1

    def handle_data(self, data: str) -> None:
        if self._field is not None:
            self._field_parts.append(data)
        if self._page_parts is not None:
            self._page_parts.append(data)

    def _finish_field(self) -> None:
        if self._current is not None and self._field is not None:
            setattr(self._current, self._field, _clean("".join(self._field_parts)))
        self._field = None
        self._field_parts = []
        self._field_depth = 0


def _scan(document: BandcampDocument) -> _PageData:
    scanner = _BandcampHtmlScanner()
    try:
        scanner.feed(document.body)
        scanner.close()
    except Exception as exc:  # HTMLParser is lenient; a failure means the document is broken.
        raise BandcampParseError(f"unreadable Bandcamp document: {type(exc).__name__}") from exc
    return scanner.data


def _require_bandcamp_page(scan: _PageData, *, has_items: bool = False) -> None:
    """Refuse a page with nothing of Bandcamp's in it: an interstitial or a redesign.

    Such a page says nothing about what exists, so it must not read as "no release there".
    """
    if not (scan.tralbums or scan.bands or has_items or scan.embeds):
        raise BandcampParseError("not a Bandcamp page: it carries no page data")


def _clean(value: object) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"-?\d+", text):
            return int(text)
    return None


def _json_value(raw: str, name: str) -> object:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BandcampParseError(f"malformed {name} JSON: {exc.msg}") from exc


def _json_object(raw: str, name: str) -> dict[str, Any]:
    value = _json_value(raw, name)
    if not isinstance(value, dict):
        raise BandcampParseError(f"{name} is not a JSON object")
    return value


def _first_object(raw_values: list[str], name: str) -> dict[str, Any] | None:
    for raw in raw_values:
        value = _json_object(raw, name)
        if value:
            return value
    return None


def _readable_json(raw: str) -> object:
    """Decode an optional block: a broken one is as good as absent."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _json_ld_documents(raw_values: list[str]) -> list[dict[str, Any]]:
    objects: list[dict[str, Any]] = []
    for raw in raw_values:
        value = _readable_json(raw)
        if isinstance(value, dict):
            objects.append(value)
        elif isinstance(value, list):
            objects.extend(item for item in value if isinstance(item, dict))
    return objects


def _embed_data(scan: _PageData) -> dict[str, Any] | None:
    for raw in scan.embeds:
        value = _readable_json(raw)
        if isinstance(value, dict) and value:
            return value
    return None


def _parse_date(value: object) -> date | None:
    text = _clean(value)
    if not text:
        return None
    try:
        parsed = parsedate_to_datetime(text)
        if parsed is not None:
            return parsed.date()
    except TypeError, ValueError, OverflowError:
        pass
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _parse_duration_text(text: str) -> int | None:
    colon = _DURATION_COLON.match(text)
    if colon is not None:
        hours, minutes, seconds = colon.groups()
        total = int(hours or 0) * 3600 + int(minutes) * 60 + float(seconds)
        return int(total)
    iso = _DURATION_ISO.match(text)
    if iso is not None:
        hours, minutes, seconds = iso.groups()
        total = int(hours or 0) * 3600 + int(minutes or 0) * 60 + float(seconds or 0)
        return int(total)
    return None


def _parse_duration(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = _clean(value)
        if not text:
            return None
        parsed = _parse_duration_text(text)
        if parsed is not None:
            return parsed
        try:
            number = float(text)
        except ValueError:
            return None
    if number < 0:
        return None
    return int(number)


def _url_host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _account_fallback(scan: _PageData) -> dict[str, Any] | None:
    """Older pages have no ``data-band``: recover name and location from markup/meta."""
    name = _clean(scan.meta.get("og:title") or "")
    if not name:
        description = _clean(scan.meta.get("description") or "")
        if description:
            name = description.split(".")[0].strip()
    if not name and not scan.locations and scan.band_id_attr is None:
        return None
    if not name and scan.page_title:
        name = scan.page_title.split("|")[-1].strip()
    if not name:
        return None
    return {
        "id": scan.band_id_attr,
        "name": name,
        "is_label": False,
        "location": scan.locations[0] if scan.locations else "",
    }


def _release_page(scan: _PageData, url: str) -> bool:
    path_parts = [part for part in urlsplit(url).path.split("/") if part]
    if path_parts and path_parts[0] in ("album", "track"):
        return True
    for raw in scan.tralbums:
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and (
            isinstance(value.get("current"), dict) or value.get("trackinfo")
        ):
            return True
    return False


def parse_account(document: BandcampDocument) -> BandcampAccount | None:
    """Read a band or label account from its page."""
    scan = _scan(document)
    # An account with a single release answers with its page, where the titles are the album's.
    on_release = _release_page(scan, document.url)
    band = _first_object(scan.bands, "data-band")
    if band is None and not on_release:
        band = _account_fallback(scan)
    if band is None:
        return None
    account_id = _as_int(band.get("id"))
    if account_id is None:
        account_id = scan.band_id_attr
    if account_id is None:
        # A page that looks like an account but carries no id is not usable as one.
        return None
    host = _url_host(document.url)
    if not host:
        host = _url_host(str(band.get("url") or band.get("https_url") or ""))
    if not host:
        subdomain = _clean(band.get("subdomain"))
        host = f"{subdomain}.bandcamp.com" if subdomain else ""
    name = _clean(band.get("name"))
    if not name and not on_release:
        name = _clean(scan.meta.get("og:title")) or _clean(scan.page_title.split("|")[-1])
    location = _clean(band.get("location")) or (scan.locations[0] if scan.locations else "")
    return BandcampAccount(
        id=account_id,
        is_label=bool(band.get("is_label")),
        host=host,
        name=name,
        location=location,
        fetched_at=document.fetched_at,
    )


def _item_type(value: object) -> BandcampItemType | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if text in _ITEM_TYPES:
        return _ITEM_TYPES[text]
    try:
        return BandcampItemType(text)
    except ValueError:
        return None


def _listed_from_parts(
    raw_id: str | None,
    item_type: object,
    release_id: object,
    *,
    url: str,
    title: str,
    artist: str,
    band_id: int | None,
    base_url: str,
) -> ListedRelease | None:
    parsed_id = _as_int(release_id)
    parsed_type = _item_type(item_type)
    if raw_id:
        match = _ITEM_ID.match(raw_id.strip())
        if match is not None:
            raw_type, raw_number = match.groups()
            if parsed_type is None:
                parsed_type = _item_type(raw_type)
            if parsed_id is None:
                parsed_id = int(raw_number)
    if parsed_type is None or parsed_id is None:
        return None
    try:
        resolved = urljoin(base_url, url.strip()) if url.strip() else ""
    except ValueError:
        resolved = ""  # one bad link is one release that cannot be fetched, not a bad page
    return ListedRelease(
        item_type=parsed_type,
        id=parsed_id,
        url=resolved,
        title=title,
        artist=artist,
        account_id=band_id,
    )


def _page_number(url: str) -> int | None:
    try:
        query = parse_qs(urlsplit(url).query)
    except ValueError:
        return None
    values = query.get("page")
    if not values:
        return None
    number = _as_int(values[-1])
    return number if number is not None and number > 0 else None


def _listing_pagination(scan: _PageData, document: BandcampDocument) -> tuple[bool, int]:
    """Read whether a later page is linked, and the highest page number the markup names.

    Only links to this listing count: a ``?page=`` link elsewhere says nothing about it.
    """
    current = _page_number(document.url) or 1
    host = _url_host(document.url)
    path = urlsplit(document.url).path.rstrip("/")
    highest = current
    for link in scan.links:
        try:
            resolved = urljoin(document.url, link.href)
            same_path = urlsplit(resolved).path.rstrip("/") == path
        except ValueError:
            continue
        if same_path and _url_host(resolved) == host:
            highest = max(highest, _page_number(resolved) or current)
    return highest > current, highest


def _has_release_links(scan: _PageData, document: BandcampDocument) -> bool:
    """Whether the page links to releases even though no structured item was readable."""
    host = _url_host(document.url)
    for link in scan.links:
        if not link.is_anchor:
            continue
        try:
            resolved = urljoin(document.url, link.href)
            parts = urlsplit(resolved)
        except ValueError:
            continue
        if host and _url_host(resolved) != host:
            continue
        segments = [part for part in parts.path.split("/") if part]
        if len(segments) > 1 and segments[0] in ("album", "track"):
            return True
    return False


def _add_client_listing_items(
    releases: dict[tuple[BandcampItemType, int], ListedRelease],
    scan: _PageData,
    document: BandcampDocument,
) -> None:
    for raw in scan.client_items:
        value = _json_value(raw, "data-client-items")
        if not isinstance(value, list):
            raise BandcampParseError("data-client-items is not a JSON list")
        for entry in value:
            if not isinstance(entry, dict):
                continue
            listed = _listed_from_parts(
                None,
                entry.get("type"),
                entry.get("id"),
                url=_clean(entry.get("page_url") or entry.get("url")),
                title=_clean(entry.get("title")),
                artist=_clean(entry.get("artist") or entry.get("artist_name")),
                band_id=_as_int(entry.get("band_id") or entry.get("selling_band_id")),
                base_url=document.url,
            )
            if listed is not None:
                releases.setdefault(listed.key, listed)


def _add_rendered_listing_items(
    releases: dict[tuple[BandcampItemType, int], ListedRelease],
    scan: _PageData,
    document: BandcampDocument,
) -> None:
    for item in scan.items:
        listed = _listed_from_parts(
            item.raw_id,
            None,
            None,
            url=item.url,
            title=item.title,
            artist=item.artist,
            band_id=item.band_id,
            base_url=document.url,
        )
        if listed is not None:
            releases.setdefault(listed.key, listed)


def _listing_releases(
    scan: _PageData, document: BandcampDocument
) -> dict[tuple[BandcampItemType, int], ListedRelease]:
    releases: dict[tuple[BandcampItemType, int], ListedRelease] = {}
    _add_client_listing_items(releases, scan, document)
    _add_rendered_listing_items(releases, scan, document)
    if releases:
        return releases
    # The /music page of an account with a single release redirects to that release.
    only = _page_release(scan, document, allow_embed=_release_page(scan, document.url))
    if only is not None:
        releases[(only.item_type, only.id)] = ListedRelease(
            item_type=only.item_type,
            id=only.id,
            url=only.url,
            title=only.title,
            artist=only.artist,
            account_id=only.account_id,
        )
    elif _has_release_links(scan, document):
        raise BandcampParseError("listing links to releases but carries no readable item data")
    return releases


def parse_listing(document: BandcampDocument) -> BandcampListingPage:
    """Read an account's listing page."""
    scan = _scan(document)
    _require_bandcamp_page(scan, has_items=bool(scan.client_items or scan.items))
    releases = _listing_releases(scan, document)
    has_more, total_pages = _listing_pagination(scan, document)
    return BandcampListingPage(
        releases=tuple(releases.values()),
        has_more=has_more,
        total_pages=total_pages,
    )


def _json_ld_label(documents: list[dict[str, Any]]) -> str:
    for document in documents:
        releases = document.get("albumRelease")
        candidates = releases if isinstance(releases, list) else ()
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            label = candidate.get("recordLabel")
            if isinstance(label, dict):
                name = _clean(label.get("name"))
                if name:
                    return name
            elif isinstance(label, str) and _clean(label):
                return _clean(label)
        label = document.get("recordLabel")
        if isinstance(label, dict):
            name = _clean(label.get("name"))
            if name:
                return name
        elif isinstance(label, str) and _clean(label):
            return _clean(label)
    return ""


def _json_ld_keywords(documents: list[dict[str, Any]]) -> list[str]:
    for document in documents:
        keywords = document.get("keywords")
        if isinstance(keywords, list):
            return [_clean(item) for item in keywords if _clean(item)]
        if isinstance(keywords, str):
            return [_clean(part) for part in keywords.split(",") if _clean(part)]
    return []


def _json_ld_upc(documents: list[dict[str, Any]]) -> str:
    for document in documents:
        releases = document.get("albumRelease")
        if isinstance(releases, list):
            for candidate in releases:
                if not isinstance(candidate, dict):
                    continue
                identifier = candidate.get("identifier") or candidate.get("gtin14")
                if isinstance(identifier, (str, int)) and _clean(identifier):
                    return _clean(identifier)
        identifier = document.get("identifier")
        if isinstance(identifier, (str, int)) and _clean(identifier):
            return _clean(identifier)
    return ""


def _artist_names(value: object) -> str:
    if isinstance(value, str):
        return _clean(value)
    if isinstance(value, dict):
        return _clean(value.get("name"))
    if isinstance(value, list):
        names = [_artist_names(item) for item in value]
        return ", ".join(name for name in names if name)
    return ""


def _json_ld_artist(documents: list[dict[str, Any]]) -> str:
    for document in documents:
        artist = _artist_names(document.get("byArtist"))
        if artist:
            return artist
    return ""


def _json_ld_title(documents: list[dict[str, Any]]) -> str:
    for document in documents:
        title = _clean(document.get("name"))
        if title:
            return title
        releases = document.get("albumRelease")
        candidates = releases if isinstance(releases, list) else [releases]
        for candidate in candidates:
            if isinstance(candidate, dict):
                title = _clean(candidate.get("name"))
                if title:
                    return title
    return ""


def _json_ld_release_date(documents: list[dict[str, Any]]) -> date | None:
    for document in documents:
        parsed = _parse_date(document.get("datePublished"))
        if parsed is not None:
            return parsed
        releases = document.get("albumRelease")
        candidates = releases if isinstance(releases, list) else [releases]
        for candidate in candidates:
            if isinstance(candidate, dict):
                parsed = _parse_date(candidate.get("datePublished"))
                if parsed is not None:
                    return parsed
    return None


def _json_ld_track_id(entry: dict[str, Any]) -> int | None:
    properties = entry.get("additionalProperty")
    if not isinstance(properties, list):
        return None
    for item in properties:
        if isinstance(item, dict) and item.get("name") == "track_id":
            return _as_int(item.get("value"))
    return None


def _json_ld_tracks(documents: list[dict[str, Any]]) -> tuple[BandcampTrack, ...]:
    for document in documents:
        raw = document.get("track")
        if isinstance(raw, dict) and isinstance(raw.get("itemListElement"), list):
            raw = raw["itemListElement"]
        if isinstance(raw, dict):
            entries: list[object] = [raw]
        elif isinstance(raw, list):
            entries = raw
        else:
            continue
        tracks: list[BandcampTrack] = []
        for index, listed in enumerate(entries, start=1):
            if not isinstance(listed, dict):
                continue
            # A ``ListItem`` wrapper holds the track in ``item``; only the position is its own.
            item = listed.get("item")
            entry = item if isinstance(item, dict) else listed
            title = _clean(entry.get("name"))
            if not title:
                continue
            number = _as_int(listed.get("position")) or index
            tracks.append(
                BandcampTrack(
                    title=title,
                    id=_json_ld_track_id(entry),
                    number=number,
                    artist=_artist_names(entry.get("byArtist")),
                    isrc=_clean(entry.get("isrc")),
                    duration_seconds=_parse_duration(entry.get("duration")),
                )
            )
        if tracks:
            return tuple(tracks)
    return ()


def _track_from(info: dict[str, Any], fallback_isrc: str = "") -> BandcampTrack:
    isrc = _clean(info.get("isrc")) or fallback_isrc
    return BandcampTrack(
        title=_clean(info.get("title")),
        id=_as_int(info.get("track_id") if info.get("track_id") is not None else info.get("id")),
        number=_as_int(
            info.get("track_num") if info.get("track_num") is not None else info.get("track_number")
        ),
        artist=_clean(info.get("artist")),
        isrc=isrc,
        duration_seconds=_parse_duration(info.get("duration")),
    )


def _dedupe_tags(values: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    tags: list[str] = []
    for value in values:
        cleaned = _clean(value)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            tags.append(cleaned)
    return tuple(tags)


def _release_type(
    tralbum: dict[str, Any],
    current: dict[str, Any],
    embed_param: dict[str, Any],
    document: BandcampDocument,
) -> BandcampItemType | None:
    raw_type = tralbum.get("item_type") or current.get("type") or embed_param.get("name")
    if raw_type is None:
        path_parts = [part for part in urlsplit(document.url).path.split("/") if part]
        if path_parts and path_parts[0] in ("album", "track"):
            raw_type = path_parts[0]
    return _item_type(raw_type)


def _release_id(
    tralbum: dict[str, Any], current: dict[str, Any], embed_param: dict[str, Any]
) -> int | None:
    for value in (tralbum.get("id"), current.get("id"), embed_param.get("value")):
        parsed = _as_int(value)
        if parsed is not None:
            return parsed
    return None


def _release_account_id(
    tralbum: dict[str, Any],
    current: dict[str, Any],
    embed: dict[str, Any],
    scan: _PageData,
) -> int:
    candidates = (
        current.get("selling_band_id"),
        current.get("band_id"),
        tralbum.get("band_id"),
        embed.get("band_id"),
    )
    for value in candidates:
        parsed = _as_int(value)
        if parsed is not None:
            return parsed
    band = _first_object(scan.bands, "data-band") or {}
    parsed = _as_int(band.get("id"))
    if parsed is None:
        raise BandcampParseError("release document has no seller account id")
    return parsed


def _release_tracks(tralbum: dict[str, Any], current: dict[str, Any]) -> tuple[BandcampTrack, ...]:
    raw_tracks = tralbum.get("trackinfo")
    if not isinstance(raw_tracks, list):
        return ()
    entries = [entry for entry in raw_tracks if isinstance(entry, dict)]
    fallback_isrc = _clean(current.get("isrc"))
    single_isrc = fallback_isrc if len(entries) == 1 else ""
    return tuple(_track_from(entry, single_isrc) for entry in entries)


def _tags_from_tralbum(raw_tags: object) -> list[str]:
    if isinstance(raw_tags, str):
        return [_clean(part) for part in raw_tags.split(",")]
    if not isinstance(raw_tags, list):
        return []
    tags: list[str] = []
    for tag in raw_tags:
        if isinstance(tag, dict):
            tags.append(_clean(tag.get("name")))
        else:
            tags.append(_clean(tag))
    return tags


def _release_from_tralbum(
    tralbum: dict[str, Any],
    scan: _PageData,
    json_ld: list[dict[str, Any]],
    document: BandcampDocument,
) -> BandcampRelease | None:
    current_value = tralbum.get("current")
    current = current_value if isinstance(current_value, dict) else {}
    embed = _embed_data(scan) or {}
    embed_param_value = embed.get("tralbum_param")
    embed_param = embed_param_value if isinstance(embed_param_value, dict) else {}

    item_type = _release_type(tralbum, current, embed_param, document)
    release_id = _release_id(tralbum, current, embed_param)
    if item_type is None or release_id is None:
        return None

    account_id = _release_account_id(tralbum, current, embed, scan)
    title = (
        _clean(current.get("title"))
        or _clean(tralbum.get("title"))
        or _clean(embed.get("album_title"))
    )
    artist = (
        _clean(tralbum.get("artist"))
        or _clean(current.get("artist"))
        or _clean(embed.get("artist"))
    )
    art_id = _as_int(current.get("art_id"))
    if art_id is None:
        art_id = _as_int(tralbum.get("art_id"))
    if art_id is None:
        art_id = _as_int(embed.get("art_id"))

    tags = _dedupe_tags(
        [*scan.tags, *_tags_from_tralbum(tralbum.get("tags"))] or _json_ld_keywords(json_ld)
    )
    release_date = (
        _parse_date(current.get("release_date"))
        or _parse_date(tralbum.get("album_release_date"))
        or _parse_date(tralbum.get("release_date"))
    )
    upc = _clean(current.get("upc")) or _clean(tralbum.get("upc")) or _json_ld_upc(json_ld)
    label = _clean(current.get("label")) or _clean(tralbum.get("label")) or _json_ld_label(json_ld)
    url = document.url or _clean(tralbum.get("url"))

    return BandcampRelease(
        item_type=item_type,
        id=release_id,
        account_id=account_id,
        title=title,
        artist=artist,
        release_date=release_date,
        upc=upc,
        label=label,
        art_id=art_id,
        url=url,
        tags=tags,
        tracks=_release_tracks(tralbum, current),
        fetched_at=document.fetched_at,
    )


def _release_from_embed(
    scan: _PageData,
    json_ld: list[dict[str, Any]],
    document: BandcampDocument,
) -> BandcampRelease | None:
    """Build a release from ``data-embed`` when a page carries no ``data-tralbum``."""
    # Nothing else names the release here, so a broken block must not read as "no release".
    embed = _embed_data(scan) or _first_object(scan.embeds, "data-embed")
    if not embed:
        return None
    embed_param_value = embed.get("tralbum_param")
    embed_param = embed_param_value if isinstance(embed_param_value, dict) else {}
    item_type = _release_type({}, {}, embed_param, document)
    release_id = _as_int(embed_param.get("value"))
    if release_id is None:
        release_id = _as_int(embed.get("id") or embed.get("album_id"))
    if item_type is None or release_id is None:
        return None

    account_id = _release_account_id({}, {}, embed, scan)
    # A track's embed names its album in ``album_title``.
    keys = ("album_title", "title")
    if item_type is BandcampItemType.track:
        keys = ("title", "album_title")
    title = next((text for key in keys if (text := _clean(embed.get(key)))), "") or _json_ld_title(
        json_ld
    )
    artist = _clean(embed.get("artist")) or _json_ld_artist(json_ld)
    tags = _dedupe_tags([*scan.tags] or _json_ld_keywords(json_ld))
    url = document.url or _clean(embed.get("url"))
    return BandcampRelease(
        item_type=item_type,
        id=release_id,
        account_id=account_id,
        title=title,
        artist=artist,
        release_date=_json_ld_release_date(json_ld),
        upc=_json_ld_upc(json_ld),
        label=_json_ld_label(json_ld),
        art_id=_as_int(embed.get("art_id")),
        url=url,
        tags=tags,
        tracks=_json_ld_tracks(json_ld),
        fetched_at=document.fetched_at,
    )


def parse_release(document: BandcampDocument) -> BandcampRelease | None:
    """Read one album or track from its page."""
    scan = _scan(document)
    _require_bandcamp_page(scan)
    return _page_release(scan, document, allow_embed=True)


def _page_release(
    scan: _PageData,
    document: BandcampDocument,
    *,
    allow_embed: bool = False,
) -> BandcampRelease | None:
    json_ld = _json_ld_documents(scan.json_ld)
    for raw in scan.tralbums:
        tralbum = _json_object(raw, "data-tralbum")
        if not tralbum:
            continue
        parsed = _release_from_tralbum(tralbum, scan, json_ld, document)
        if parsed is not None:
            return parsed
    if allow_embed:
        parsed = _release_from_embed(scan, json_ld, document)
        if parsed is not None:
            return parsed
    # A Bandcamp page without release data is a deleted/hidden release or not a release.
    return None


_SEARCH_KINDS = {
    "b": BandcampEntityType.account,
    "a": BandcampEntityType.album,
    "t": BandcampEntityType.track,
}


def _search_credit(text: str) -> tuple[str, str]:
    """Split a search subhead into the credited account and its album name."""
    cleaned = _clean(text)
    lower = cleaned.lower()
    if lower.startswith("from "):
        rest = cleaned[5:].strip()
        album, separator, artist = rest.rpartition(" by ")
        if separator:
            return artist.strip(), album.strip()
        return "", rest
    if lower.startswith("by "):
        return cleaned[3:].strip(), ""
    marker = lower.find(" by ")
    if marker >= 0:
        return cleaned[marker + 4 :].strip(), ""
    return cleaned, ""


def _search_data(item: _SearchResultItem) -> dict[str, Any] | None:
    try:
        raw = json.loads(item.raw_search)
    except json.JSONDecodeError:
        return None
    return raw if isinstance(raw, dict) else None


def parse_search_page(document: BandcampDocument) -> BandcampSearchPage:
    """Read one page of search results.

    A page without the results block, or whose results are all unreadable, is an interstitial
    or a redesign; reading it as "nothing found" would be saved as the answer.
    """
    scanner = _SearchHtmlScanner()
    try:
        scanner.feed(document.body)
        scanner.close()
    except Exception as exc:
        raise BandcampParseError(f"unreadable search document: {type(exc).__name__}") from exc
    if not (scanner.has_results or scanner.items):
        raise BandcampParseError("not a Bandcamp search page: it has no results block")
    readable = [(item, raw) for item in scanner.items if (raw := _search_data(item)) is not None]
    if scanner.items and not readable:
        raise BandcampParseError("search results carry no readable data")

    hits: dict[tuple[BandcampEntityType, int], BandcampSearchHit] = {}
    for item, raw in readable:
        kind = _SEARCH_KINDS.get(_clean(raw.get("type")).lower())
        entry_id = _as_int(raw.get("id"))
        if kind is None or entry_id is None:
            continue
        url = _clean(item.item_url) or _clean(item.heading_href)
        if not url:
            continue
        if url.startswith("/"):
            url = urljoin(document.url, url)
        is_label = kind is BandcampEntityType.account and "label" in _clean(item.item_type).lower()
        if kind is BandcampEntityType.account:
            account_name, album_name, location = "", "", _clean(item.subhead)
        else:
            account_name, album_name = _search_credit(item.subhead)
            location = ""
        hit = BandcampSearchHit(
            kind=kind,
            id=entry_id,
            name=_clean(item.heading),
            url=url,
            account_name=account_name,
            album_name=album_name,
            is_label=is_label,
            location=location,
        )
        hits.setdefault((kind, entry_id), hit)

    current = _page_number(document.url) or 1
    total = max(scanner.page_numbers, default=current)
    total = max(total, current)
    return BandcampSearchPage(
        hits=tuple(hits.values()),
        has_more=current < total,
        total_pages=total,
    )


class HtmlBandcampParser:
    """Object-form adapter for the parsing functions."""

    def parse_account(self, document: BandcampDocument) -> BandcampAccount | None:
        return parse_account(document)

    def parse_listing(self, document: BandcampDocument) -> BandcampListingPage:
        return parse_listing(document)

    def parse_release(self, document: BandcampDocument) -> BandcampRelease | None:
        return parse_release(document)

    def parse_search_page(self, document: BandcampDocument) -> BandcampSearchPage:
        return parse_search_page(document)


def embedded_data(body: str) -> dict[str, Any]:
    """Return what a stored page says about what it shows: its JSON-LD and ``data-band``.

    For showing to a person. The rest of a page is left out on purpose: it holds the session of
    whoever fetched it and, in ``data-tralbum``, addresses that play the tracks.
    """
    try:
        scan = _scan(BandcampDocument(url="", body=body, content_type="", fetched_at=None))
    except BandcampParseError:
        return {}
    found: dict[str, Any] = {}
    if documents := _json_ld_documents(scan.json_ld):
        found["ld_json"] = documents
    for raw in scan.bands:
        if isinstance(band := _readable_json(raw), dict) and band:
            found["band"] = band
            break
    return found
