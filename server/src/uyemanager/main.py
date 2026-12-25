from uyemanager.cli.app import (
    app,
)
from uyemanager.utils.console import (
    get_console,
)
from uyemanager.utils.log import (
    setup_logging,
)


def main() -> None:
    setup_logging()
    get_console()
    app()
