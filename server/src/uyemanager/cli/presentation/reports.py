"""Dispatch presentation without coupling command modules."""

from uyecat.app.dto import (
    ScrapeReport,
)
from uyecat.app.scrape_bandcamp import (
    BandcampReport,
)
from uyecat.app.scrape_discogs import (
    DiscogsReport,
)
from uyecat.app.scrape_label import (
    LabelReport,
)
from uyemanager.app.deepen import (
    DeepenReport,
)
from uyemanager.app.resume import (
    ResumeReport,
)
from uyemanager.cli.presentation import (
    bandcamp,
    discogs,
)
from uyemanager.cli.presentation.library import (
    render,
    render_deepen,
)
from uyemanager.cli.presentation.scrape import (
    render_label,
    render_report,
)


def render_resume(report: ResumeReport) -> None:
    if isinstance(report, ScrapeReport):
        render_report(report)
    elif isinstance(report, LabelReport):
        render_label(report)
    elif isinstance(report, DeepenReport):
        render_deepen(report)
    elif isinstance(report, DiscogsReport):
        discogs.render_report(report)
    elif isinstance(report, BandcampReport):
        bandcamp.render_report(report)
    else:
        render(report)
