"""`discogs search` fails early and clearly with no token, and never opens a connection."""

import respx
from typer.testing import CliRunner

from tests.conftest import (
    make_settings,
)
from uyemanager.cli.app import (
    app,
)
from uyemanager.cli.runner import (
    run_with_discogs,
)


@respx.mock
def test_search_without_a_token_exits_one_before_any_request(
    runner: CliRunner, monkeypatch: object
) -> None:
    route = respx.get("https://api.discogs.com/database/search")
    settings = make_settings()
    monkeypatch.setattr(  # type: ignore[attr-defined]
        "uyemanager.cli.runner.get_settings", lambda: settings
    )

    result = runner.invoke(app, ["discogs", "search", "artist", "aphex"])

    assert result.exit_code == 1
    assert "UYECAT_DISCOGS_TOKEN" in result.output
    assert route.call_count == 0


def test_the_runner_helper_is_exported() -> None:
    assert callable(run_with_discogs)
