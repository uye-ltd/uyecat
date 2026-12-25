"""Runs the task of a step through the use case of its kind, with the clients of its source."""

from typing import Final

from uyecat.app.scrape_bandcamp import (
    ScrapeBandcampUseCase,
)
from uyecat.app.scrape_discogs import (
    ScrapeDiscogsUseCase,
)
from uyecat.app.stop import (
    NO_LIMITS,
    RunLimits,
)
from uyecat.domain.models import (
    TaskKind,
)
from uyemanager.app.resume import (
    BandcampResumeSpec,
    DiscogsResumeSpec,
    ResumeReport,
    ResumeSpec,
    ResumeTaskUseCase,
    resume_bandcamp,
    resume_spec,
)
from uyemanager.core.container import (
    AuthMode,
    app_context,
    bandcamp_context,
    discogs_context,
    scrape_defaults,
)
from uyemanager.core.settings import (
    Settings,
    settings_for_market,
)
from uyemanager.jobs.work_queue import (
    Lease,
)
from uyemanager.worker.slices import (
    SliceRun,
)

# These begin at the beginning every time, so in slices a long one would never see its end. They
# are cheap: a request brings fifty items.
UNSLICED: Final = frozenset(
    {TaskKind.followed_artists, TaskKind.saved_tracks, TaskKind.saved_albums, TaskKind.playlist}
)


class StepRunner:
    """Every slice opens its clients anew: a budget is compared with all that a client has sent."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def __call__(self, lease: Lease, run: SliceRun) -> ResumeReport:
        """Go on with the task of *lease* until its end, its budget or a stop asked of *run*.

        Raises:
            ScraperError: it could not start, for want of a login or a token, say.
        """
        spec = resume_spec(lease.task, True, scrape_defaults(self._settings))
        unsliced = lease.step.kind in UNSLICED
        limits = NO_LIMITS if unsliced else RunLimits(max_requests=lease.max_requests)
        if isinstance(spec, DiscogsResumeSpec):
            return await self._discogs(spec, run, limits)
        if isinstance(spec, BandcampResumeSpec):
            return await self._bandcamp(spec, run, limits)
        return await self._spotify(spec, run, limits)

    async def _discogs(
        self, spec: DiscogsResumeSpec, run: SliceRun, limits: RunLimits
    ) -> ResumeReport:
        async with discogs_context(self._settings, limits=limits) as context:
            run.attach(context.stop)
            use_case = ScrapeDiscogsUseCase(
                context.gateway, context.uow_factory, stop=context.stop, progress=run
            )
            return await use_case.execute(spec.request, existing_task=spec.task)

    async def _bandcamp(
        self, spec: BandcampResumeSpec, run: SliceRun, limits: RunLimits
    ) -> ResumeReport:
        async with bandcamp_context(self._settings, limits=limits) as context:
            run.attach(context.stop)
            use_case = ScrapeBandcampUseCase(
                context.fetcher,
                context.parser,
                context.uow_factory,
                stop=context.stop,
                progress=run,
            )
            return await resume_bandcamp(use_case, spec)

    async def _spotify(self, spec: ResumeSpec, run: SliceRun, limits: RunLimits) -> ResumeReport:
        async with app_context(
            settings_for_market(spec.request.market, self._settings),
            auth=AuthMode.user if spec.user_auth else AuthMode.app,
            scopes=spec.scopes,
            limits=limits,
        ) as context:
            run.attach(context.stop)
            return await ResumeTaskUseCase(
                context.gateway,
                context.library,
                context.uow_factory,
                parse_reference=context.parse_reference,
                stop=context.stop,
                progress=run,
                allow_undocumented=context.settings.api.allow_undocumented,
                rates=context.read_rates,
            ).execute(spec)
