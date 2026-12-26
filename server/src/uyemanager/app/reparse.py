"""Parse the stored responses of every source again, as ``uyecat backfill`` does for one."""

from collections.abc import Awaitable, Callable

from uyecat.app.stop import (
    StopController,
)
from uyecat.domain.bandcamp_ports import (
    BandcampParser,
    BandcampUnitOfWorkFactory,
)
from uyecat.domain.discogs_ports import (
    DiscogsPayloadDecoder,
    DiscogsUnitOfWorkFactory,
)
from uyecat.domain.ports import (
    PayloadDecoder,
    UnitOfWorkFactory,
)
from uyemanager.app.backfill import (
    BackfillUseCase,
    BandcampBackfillUseCase,
    DiscogsBackfillUseCase,
)

# Told how many responses have been read, and how many there are.
type Progress = Callable[[int, int], None]


class ReparseStoredUseCase:
    """One source after the other. It asks no source, and starts over when run again."""

    def __init__(
        self,
        *,
        spotify: tuple[UnitOfWorkFactory, PayloadDecoder],
        discogs: tuple[DiscogsUnitOfWorkFactory, DiscogsPayloadDecoder],
        bandcamp: tuple[BandcampUnitOfWorkFactory, BandcampParser],
        count: Callable[[], Awaitable[int]],
    ) -> None:
        self._spotify = spotify
        self._discogs = discogs
        self._bandcamp = bandcamp
        self._count = count

    async def execute(self, stop: StopController, progress: Progress) -> bool:
        """Return whether everything was read: False when *stop* cut it short."""
        total = await self._count()
        done = 0
        progress(done, total)

        def on_page(read: int) -> None:
            nonlocal done
            done += read
            progress(done, total)

        report = await BackfillUseCase(*self._spotify, stop=stop, on_page=on_page).execute()
        if not report.stop_reason:
            discogs = DiscogsBackfillUseCase(*self._discogs, stop=stop, on_page=on_page)
            report = await discogs.execute()
        if not report.stop_reason:
            bandcamp = BandcampBackfillUseCase(*self._bandcamp, stop=stop, on_page=on_page)
            report = await bandcamp.execute()
        return not report.stop_reason
