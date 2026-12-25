"""What is stored, what a deep pass would still owe, and what the allowance forbids."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from uyecat.app.estimates import (
    DEFAULT_READ_RATES,
    ReadRates,
)
from uyecat.app.quota import (
    QuotaView,
)
from uyecat.domain.models import (
    LibraryStatus,
)
from uyecat.domain.ports import (
    UnitOfWorkFactory,
)
from uyemanager.app.deepen import (
    DeepenRequest,
    survey,
)
from uyemanager.app.queries import (
    CostEstimate,
)


@dataclass(frozen=True, slots=True)
class LibraryView:
    status: LibraryStatus
    quota: QuotaView
    cost: CostEstimate


class LibraryStatusUseCase:
    """How much of the library is stored, and what a sweep would still owe.

    What is owed depends on what is asked for, so it is asked with the request ``deepen``
    would run, and the two cannot disagree.

    Reads only the database, so it answers with an exhausted quota and needs no scopes —
    which is the point, since answering "when can I run again" must not need a request.
    """

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        rates: ReadRates = DEFAULT_READ_RATES,
    ) -> None:
        self._uow_factory = uow_factory
        self._rates = rates
        self._clock = clock

    async def execute(self, request: DeepenRequest) -> LibraryView:
        now = self._clock()
        async with self._uow_factory() as uow:
            return LibraryView(
                status=await uow.queries.library_status(),
                quota=QuotaView(limits=tuple(await uow.quotas.rate_limits()), now=now),
                cost=await survey(uow, request, now - request.stale_after, self._rates),
            )
