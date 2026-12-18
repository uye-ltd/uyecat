"""Dispatch presentation without coupling command modules."""

from spotify_scraper.app.deepen import DeepenReport
from spotify_scraper.app.dto import ScrapeReport
from spotify_scraper.app.resume import ResumeReport
from spotify_scraper.app.scrape_bandcamp import BandcampReport
from spotify_scraper.app.scrape_discogs import DiscogsReport
from spotify_scraper.app.scrape_label import LabelReport
from spotify_scraper.cli.presentation import bandcamp, discogs
from spotify_scraper.cli.presentation.library import render, render_deepen
from spotify_scraper.cli.presentation.scrape import render_label, render_report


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
