from typing import Annotated

from typer import Option

from uyemanager.api.serve import (
    run_server,
)
from uyemanager.core.settings import (
    get_settings,
)


def serve(
    host: Annotated[
        str | None, Option(help="Address to listen on, instead of UYECAT_API_HOST.")
    ] = None,
    port: Annotated[
        int | None, Option(help="Port to listen on, instead of UYECAT_API_PORT.")
    ] = None,
    reload: Annotated[bool, Option("--reload", help="Restart when the code changes.")] = False,
) -> None:
    """Serve the HTTP API until stopped."""
    server = get_settings().server
    run_server(host=host or server.host, port=port or server.port, reload=reload)
