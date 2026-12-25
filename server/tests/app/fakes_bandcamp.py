"""An in-memory Bandcamp fetcher and parser for use-case and CLI tests.

The fetcher hands out a document whose body names what was asked for; the parser reads that
name back and answers from canned data. Nothing here knows any real page format.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampDocument,
    BandcampDocumentKind,
    BandcampEntityType,
    BandcampItemType,
    BandcampListingPage,
    BandcampLocator,
    BandcampRelease,
    BandcampSearchHit,
    BandcampSearchPage,
    BandcampTrack,
    ListedRelease,
)
from uyecat.domain.errors import (
    BandcampNotFoundError,
    BandcampParseError,
)

ALBUM = BandcampItemType.album
TRACK = BandcampItemType.track
ACCOUNT_URL = "https://label.example.com"
OTHER_URL = "https://other.example.com"
LABEL_ID = 100
BAND_ID = 200


def release_url(item_type: BandcampItemType, release_id: int, site: str = ACCOUNT_URL) -> str:
    return f"{site}/{item_type.value}/{release_id}"


def listed(item_type: BandcampItemType, release_id: int, **kwargs: object) -> ListedRelease:
    return ListedRelease(
        item_type=item_type,
        id=release_id,
        url=release_url(item_type, release_id),
        title=f"{item_type.value} {release_id}",
        **kwargs,  # type: ignore[arg-type]
    )


def full(
    item_type: BandcampItemType, release_id: int, *, account_id: int = LABEL_ID, **kwargs: object
) -> BandcampRelease:
    base: dict[str, object] = {
        "title": f"{item_type.value} {release_id}",
        "artist": "Some Band",
        "url": release_url(item_type, release_id),
        "tags": ("ambient", "drone"),
        "tracks": (
            BandcampTrack(title="One", id=release_id + 1000, number=1, isrc="GB1234567890"),
        ),
        "release_date": datetime(2020, 5, 1, tzinfo=UTC).date(),
        "upc": "0123456789012",
        "label": "Label",
    }
    base.update(kwargs)
    return BandcampRelease(item_type=item_type, id=release_id, account_id=account_id, **base)  # type: ignore[arg-type]


@dataclass
class FakeBandcamp:
    """Both ports in one object. Every fetch is one request, recorded in ``calls``.

    ``failures`` maps a call key (``release:album:5``, ``listing:2``, ``account``) to an
    exception raised by that call while the entry stays; a test removes it for the next run.
    """

    account: BandcampAccount | None = None
    pages: list[BandcampListingPage] = field(default_factory=list)
    releases: dict[tuple[BandcampItemType, int], BandcampRelease | None] = field(
        default_factory=dict
    )
    missing: set[tuple[BandcampItemType, int]] = field(default_factory=set)
    failures: dict[str, Exception] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)
    search_hits: dict[str, list[BandcampSearchHit]] = field(default_factory=dict)
    search_pages: dict[tuple[str, str], tuple[BandcampSearchPage, ...]] = field(
        default_factory=dict
    )
    not_ready: Exception | None = None
    on_search: Callable[[str], None] | None = None

    @property
    def request_count(self) -> int:
        return len(self.calls)

    def count(self, prefix: str) -> int:
        return sum(1 for call in self.calls if call.startswith(prefix))

    def check_ready(self) -> None:
        if self.not_ready is not None:
            raise self.not_ready

    async def fetch(self, locator: BandcampLocator) -> BandcampDocument:
        if locator.kind is BandcampDocumentKind.account:
            key = "account"
        elif locator.kind is BandcampDocumentKind.listing:
            key = f"listing:{locator.page}"
        else:
            key = f"release:{self._release_of(locator.url)}"
        self.calls.append(key)
        if key in self.failures:
            raise self.failures[key]
        if (
            key.startswith("release:")
            and self._release_of(locator.url, as_key=True) in self.missing
        ):
            raise BandcampNotFoundError(key)
        if key.startswith("listing:") and int(key.split(":")[1]) > len(self.pages):
            raise BandcampNotFoundError(key)
        return BandcampDocument(
            url=locator.url, body=key, content_type="text/plain", fetched_at=datetime.now(UTC)
        )

    async def search(
        self,
        query: str,
        *,
        kind: BandcampEntityType | None = None,
        page: int = 1,
    ) -> BandcampDocument:
        key = f"search:{query}"
        detailed = f"{key}:{kind.value}" if kind is not None else key
        self.calls.append(detailed if page == 1 else f"{detailed}:page={page}")
        if self.on_search is not None:
            self.on_search(self.calls[-1])
        if key in self.failures:
            raise self.failures[key]
        if detailed in self.failures:
            raise self.failures[detailed]
        body = json.dumps(
            {
                "query": query,
                "kind": kind.value if kind is not None else None,
                "page": page,
            }
        )
        return BandcampDocument(
            url=key, body=body, content_type="application/json", fetched_at=datetime.now(UTC)
        )

    @staticmethod
    def _release_of(url: str, *, as_key: bool = False) -> str | tuple[BandcampItemType, int]:
        kind, number = url.rsplit("/", 2)[-2:]
        if as_key:
            return (BandcampItemType(kind), int(number))
        return f"{kind}:{number}"

    def parse_account(self, document: BandcampDocument) -> BandcampAccount | None:  # noqa: ARG002
        return self.account

    def parse_listing(self, document: BandcampDocument) -> BandcampListingPage:
        page = int(document.body.split(":")[1])
        if page > len(self.pages):
            raise BandcampParseError("no such page")
        return self.pages[page - 1]

    def parse_release(self, document: BandcampDocument) -> BandcampRelease | None:
        kind, number = document.body.split(":")[1:]
        return self.releases.get((BandcampItemType(kind), int(number)))

    def parse_search_page(self, document: BandcampDocument) -> BandcampSearchPage:
        payload = json.loads(document.body)
        query = payload["query"]
        kind = payload.get("kind") or ""
        page = int(payload.get("page", 1))
        pages = self.search_pages.get((query, kind))
        if pages is not None:
            if 1 <= page <= len(pages):
                return pages[page - 1]
            return BandcampSearchPage()
        hits = tuple(
            hit for hit in self.search_hits.get(query, []) if not kind or hit.kind.value == kind
        )
        return BandcampSearchPage(hits=hits, has_more=False, total_pages=1)
