"""Exports the OpenAPI document the client is generated from."""

import json
import sys
from collections.abc import Sequence
from pathlib import Path

from uyemanager.api.main import (
    create_app,
)
from uyemanager.core.settings import (
    ServerSettings,
    Settings,
)


def render_openapi() -> str:
    """Render the document with stable formatting. It does not depend on the environment."""
    server = ServerSettings(_env_file=None, environment="test", dev_user=None)  # type: ignore[call-arg]
    application = create_app(Settings(server=server))
    return json.dumps(application.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: Sequence[str] | None = None) -> None:
    """Write the document to the path given as the only argument."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        raise SystemExit("usage: python -m uyemanager.api.openapi <output.json>")
    output = Path(args[0])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_openapi(), encoding="utf-8")


if __name__ == "__main__":
    main()
