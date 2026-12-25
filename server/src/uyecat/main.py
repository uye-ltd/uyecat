from uyecat.cli.app import app
from uyecat.utils.console import get_console
from uyecat.utils.log import setup_logging


def main() -> None:
    setup_logging()
    get_console()
    app()
