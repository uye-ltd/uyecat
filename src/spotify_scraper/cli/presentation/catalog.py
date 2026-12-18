"""Presentation of catalog builds: counters only, since Discogs data is not for display."""

from rich.table import Table

from spotify_scraper.app.build_catalog import CatalogBuildReport
from spotify_scraper.utils.console import get_console

console = get_console()


def render_build(report: CatalogBuildReport) -> None:
    table = Table(title="catalog build", show_header=False)
    for key, value in report.counters.items():
        table.add_row(key, str(value))
    console.print(table)
