from spotify_scraper.cli.app import app
from spotify_scraper.utils.console import get_console
from spotify_scraper.utils.log import setup_logging


def main() -> None:
    setup_logging()
    get_console()
    app()
