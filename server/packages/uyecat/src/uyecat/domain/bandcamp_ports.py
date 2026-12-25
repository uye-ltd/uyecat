"""Bandcamp ports: two extension points and the repository.

``BandcampFetcher`` and ``BandcampParser`` are the only places where Bandcamp is actually
read, and neither assumes HTML: a locator goes in, a text document comes out, and the parser
turns that document into domain objects. A later implementation may therefore read web pages,
an official API or an export file without the use case changing. Which of those is allowed is
decided outside this code; see ``docs/bandcamp.md``.

Common rules for implementers
-----------------------------
* Every optional field must tolerate being absent or ``null`` in the source: return ``""``
  for text, ``None`` for numbers, dates and ids, an empty tuple for lists. Live data has
  gaps that recorded samples do not.
* Never raise anything but ``ScraperError`` subclasses (``domain.errors``). Anything else is
  a bug and ends the process with a traceback instead of a recorded outcome.
* The use case sends the fetcher at most one locator at a time and rate limiting is the
  fetcher's job (``BandcampSettings.requests_per_second``).
"""

from collections.abc import Sequence
from types import TracebackType
from typing import Protocol, Self, runtime_checkable
from uuid import UUID

from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampAccountStatus,
    BandcampDocument,
    BandcampEntityType,
    BandcampItemType,
    BandcampListingPage,
    BandcampLocator,
    BandcampRawPayload,
    BandcampRelease,
    BandcampSearchPage,
    ListedRelease,
    SyncState,
)
from uyecat.domain.ports import (
    SourceProvenance,
    TaskRepository,
)


class BandcampFetcher(Protocol):
    """Turns a locator into a document. Knows transport, not meaning."""

    @property
    def request_count(self) -> int:
        """Fetches issued by this process so far; ``--max-requests`` is checked against it."""
        ...

    def check_ready(self) -> None:
        """Say before any work whether fetching is possible at all.

        Called once per run, first. Raise a ``ScraperError`` when there is nothing to run with
        (an unimplemented source, a missing key): the command then fails and leaves no trace
        in the task history. Must not send a request; usually does nothing.
        """
        ...

    async def fetch(self, locator: BandcampLocator) -> BandcampDocument:
        """Return the document for ``locator``.

        ``locator.kind`` says what is wanted; ``locator.page`` is the 1-based listing page.
        A page past the end of a listing may be answered either way: with an empty document
        the parser reads as an empty page, or with ``BandcampNotFoundError``.

        Raises:
            BandcampNotFoundError: nothing exists there (the HTTP 404 equivalent).
            BandcampBlockedError: access is refused or challenged. The run stops, committed
                work is kept, and the use case never retries. The fetcher raises it only after
                any fallback it is configured with was refused too; a fallback that itself
                breaks is a plain ``BandcampError``.
            QuotaExhaustedError: the source asks to be left alone for longer than this run
                will wait; the run ends as ``partial`` and a re-run continues it.
            BandcampRedirectError: the URL redirects in a loop or too many times. Not
                retried, and it does not count towards the failures that end a run.
            BandcampError: any other failure of the transport.
        """
        ...

    async def search(
        self,
        query: str,
        *,
        kind: BandcampEntityType | None = None,
        page: int = 1,
    ) -> BandcampDocument:
        """Search Bandcamp for an account, an album, a track, or every kind.

        ``page`` counts from 1. The document body is whatever shape the source's search
        returns; the parser gives it meaning with ``parse_search_page``. ``kind`` narrows the
        search when the caller knows what it is looking for and is only a hint to the source.
        """
        ...


class BandcampParser(Protocol):
    """Turns a document into domain objects. Knows meaning, not transport."""

    def parse_account(self, document: BandcampDocument) -> BandcampAccount | None:
        """Read an account document.

        It may be the page of one of the account's releases; the account is then the one the
        site belongs to, which need not be the seller of that release.

        ``None`` means the document holds no account (it was deleted or is not one). The
        ``host`` of the result should be the host of the URL the account was asked for: the
        use case finds a stored account again by that host.

        Raises:
            BandcampParseError: the document is not readable at all.
        """
        ...

    def parse_listing(self, document: BandcampDocument) -> BandcampListingPage:
        """Read one page of an account's listing.

        Pagination is carried by ``has_more``; the use case counts pages and asks for the
        next locator itself. An empty page ends the listing whatever ``has_more`` says. A
        release listed without a ``url`` cannot be fetched later, so give it whenever the
        source does. A document that is the page of a release, as an account with a single
        release answers, is a listing of that release.

        Raises:
            BandcampParseError: the document is not readable, or is not a page of the source.
                Such a page is not an empty listing.
        """
        ...

    def parse_release(self, document: BandcampDocument) -> BandcampRelease | None:
        """Read a release document.

        ``None`` means the document holds no such release: deleted or hidden. The run records
        it as gone and does not ask again until ``--force``. The release's ``account_id`` is
        the seller and is required; ``artist`` is free text and may differ from the seller.
        ``item_type`` and ``id`` must be the release's own: a document that answers for
        another key than the one asked is also treated as gone, never stored under the
        wrong id.

        Raises:
            BandcampParseError: the document is not readable, or is not a page of the source.
                Such a page says nothing about the release, which is not gone.
        """
        ...

    def parse_search_page(self, document: BandcampDocument) -> BandcampSearchPage:
        """Read one page of search results, including whether another page follows.

        Hits may be accounts (with ``is_label`` and ``location``), albums, or tracks. A
        track hit whose ``album_id`` or ``album_name`` is set belongs to an album rather than
        being a standalone release; callers use that to avoid turning every album track into
        another release. ``None`` ``total_pages`` means the source did not say; ``has_more``
        is what callers follow. An empty page ends the search whatever ``has_more`` says.

        Raises:
            BandcampParseError: the document is not readable, or is not a search result of
                the source. Such a page is not an empty search.
        """
        ...


@runtime_checkable
class BandcampRepository(Protocol):
    """Writes never let a stub overwrite a fetched row; a full write always replaces a stub."""

    async def upsert_accounts(self, accounts: Sequence[BandcampAccount]) -> None:
        """Store accounts. Rows with ``is_stub`` set are inserted only where nothing is stored."""
        ...

    async def upsert_release(self, release: BandcampRelease) -> None:
        """Store a fetched release and replace its tracks and tags.

        The seller account is stubbed first, so the release never dangles and a fetched
        account is never touched. A stored release is no longer gone afterwards.
        """
        ...

    async def record_listing_page(
        self,
        account_id: int,
        releases: Sequence[ListedRelease],
        *,
        page: int,
        total_pages: int | None,
        has_more: bool,
    ) -> None:
        """Link listed releases to the account and advance its state, in one statement group.

        Unknown releases are stubbed (and so are their sellers), so a run that dies cannot
        mark a page done without its items. Completes the state when ``has_more`` is false.
        """
        ...

    async def unfetched_releases(
        self,
        account_id: int,
        *,
        after: tuple[BandcampItemType, int] | None = None,
        limit: int | None = None,
    ) -> list[ListedRelease]:
        """Return the listed releases still to fetch, lowest ``(item_type, id)`` first.

        That is stubs, and after ``reset_sync_state`` also releases fetched before the reset.
        Releases recorded as gone are never returned. ``after`` keeps only the keys past it.
        """
        ...

    async def mark_gone(self, item_type: BandcampItemType, release_id: int) -> None:
        """Remember that a release does not exist (any more), so it is not asked again."""
        ...

    async def mark_feature(self, item_type: BandcampItemType, release_id: int) -> None:
        """Remember that a stored release was found as a feature of a searched artist."""
        ...

    async def get_sync_state(self, account_id: int) -> SyncState | None: ...

    async def reset_sync_state(self, account_id: int) -> None:
        """Start the account over (``--force``).

        Page 1, not completed; its releases become due for a refetch and anything recorded
        as gone is tried again. All of it stays resumable by a plain re-run.
        """
        ...

    async def refresh_listing(self, account_id: int) -> None:
        """Re-open the listing (``--refresh``) without making fetched releases due again.

        Page 1, not completed, but full releases stay current; a re-walk only adds stubs for
        releases that are new to the listing and fetches those. Refetches that an unfinished
        ``--force`` still owes stay due.
        """
        ...

    async def upsert_raw_payloads(self, payloads: Sequence[BandcampRawPayload]) -> None: ...

    async def max_raw_payload_id(self) -> int:
        """Return the highest stored ``row_id``, 0 when there is none."""
        ...

    async def raw_payload_page(
        self, *, after_id: int, through_id: int, limit: int
    ) -> list[BandcampRawPayload]:
        """Read documents with ``after_id < row_id <= through_id``, in ``row_id`` order."""
        ...

    async def get_account(self, account_id: int) -> BandcampAccount | None: ...

    async def get_account_by_host(self, host: str) -> BandcampAccount | None:
        """Find an account by host, preferring a fetched row over a stub."""
        ...

    async def get_release(
        self, item_type: BandcampItemType, release_id: int
    ) -> BandcampRelease | None: ...

    async def account_statuses(self) -> list[BandcampAccountStatus]:
        """One summary per stored account, including listing progress and release counts."""
        ...


@runtime_checkable
class BandcampUnitOfWork(Protocol):
    """Transaction boundary exposing the Bandcamp repository and the task journal."""

    bandcamp: BandcampRepository
    provenance: SourceProvenance
    tasks: TaskRepository

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class BandcampUnitOfWorkFactory(Protocol):
    """Opens a unit of work; given a task, every entity written in it is linked to that task."""

    def __call__(self, task_id: UUID | None = None) -> BandcampUnitOfWork: ...
