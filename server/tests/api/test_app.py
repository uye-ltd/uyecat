"""Health, metrics, request ids, logs, the Host check and the exported schema."""

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from structlog.testing import capture_logs

from tests.api.world import (
    API,
    World,
    build_app,
    serving,
)
from uyemanager.api import (
    openapi,
    serve,
)
from uyemanager.api.openapi import (
    render_openapi,
)
from uyemanager.utils.misc import (
    find_project_root,
)

COMMITTED = find_project_root().parent / "client" / "openapi" / "openapi.json"


async def test_health_and_metrics_need_no_login(world: World) -> None:
    async with serving(build_app(world)) as client:
        live = await client.get("/live")
        ready = await client.get("/ready")
        world.database_up = False
        away = await client.get("/ready")
        metrics = await client.get("/metrics", headers={"Host": "10.0.0.7"})
        foreign = await client.get("/live", headers={"Host": "elsewhere.test"})

    assert live.json() == {"status": "ok"}
    assert (ready.status_code, ready.json()) == (200, {"status": "ok", "database": "ok"})
    assert (away.status_code, away.json()["database"]) == (503, "unavailable")
    assert 'app_http_requests_total{method="GET",route="/ready",status="503"}' in metrics.text
    assert foreign.status_code == 400


async def test_requests_are_logged_by_id_and_without_credentials(world: World) -> None:
    token = world.realm.token()
    given = str(uuid4())
    async with serving(build_app(world), token) as client:
        with capture_logs() as logs:
            kept = await client.get(f"{API}/me", headers={"X-Request-ID": given})
            made = await client.get(f"{API}/nothing?secret=1", headers={"X-Request-ID": "x"})

    assert kept.headers["x-request-id"] == given
    assert UUID(made.headers["x-request-id"])
    assert (made.status_code, made.json()["request_id"]) == (404, made.headers["x-request-id"])
    assert [(log["route"], log["status"]) for log in logs] == [
        (f"{API}/me", 200),
        ("unmatched", 404),
    ]
    assert token not in str(logs)
    assert "secret" not in str(logs)


async def test_an_unexpected_error_says_nothing_of_itself(world: World) -> None:
    async with serving(build_app(world), world.realm.token()) as client:
        assert world.context

        async def fail() -> Any:  # noqa: ANN401
            raise RuntimeError("password=hunter2")

        world.context.manage.settings = fail  # type: ignore[method-assign]
        response = await client.get(f"{API}/settings")

    assert response.status_code == 500
    assert "hunter2" not in response.text


async def test_the_schema_is_not_served_in_production(world: World) -> None:
    async with serving(build_app(world)) as client:
        test = await client.get("/openapi.json")
    async with serving(build_app(world, environment="production")) as client:
        production = [await client.get(path) for path in ("/openapi.json", "/docs")]

    assert test.status_code == 200
    assert [response.status_code for response in production] == [404, 404]


async def test_a_server_without_any_login_says_so(world: World) -> None:
    application = build_app(world)
    with capture_logs() as logs:
        async with serving(application):
            pass

    assert logs[0]["log_level"] == "warning"


def test_the_committed_schema_is_current() -> None:
    assert COMMITTED.read_text(encoding="utf-8") == render_openapi(), (
        "run `uv run poe openapi` in server/"
    )


def test_operation_ids_are_unique() -> None:
    document = json.loads(render_openapi())
    ids = [item["operationId"] for path in document["paths"].values() for item in path.values()]

    assert len(ids) == len(set(ids))


def test_the_schema_is_exported_to_a_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = tmp_path / "nested" / "openapi.json"
    monkeypatch.setattr("sys.argv", ["openapi", str(output)])

    openapi.main()

    assert output.read_text() == render_openapi()
    with pytest.raises(SystemExit, match="usage"):
        openapi.main([])


def test_the_server_is_started_with_our_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[tuple[str, dict[str, Any]]] = []
    logging_set: list[bool] = []
    monkeypatch.setattr("uvicorn.run", lambda app, **options: started.append((app, options)))
    monkeypatch.setattr(serve, "setup_logging", lambda: logging_set.append(True))
    monkeypatch.setattr(serve, "create_app", lambda: "application")

    serve.run_server(host="127.0.0.1", port=8040, reload=True)

    ((app, options),) = started
    assert app == "uyemanager.api.serve:app_factory"
    assert (options["port"], options["access_log"], options["log_config"]) == (8040, False, None)
    assert all(Path(directory).is_dir() for directory in options["reload_dirs"])
    assert serve.app_factory() == "application"  # type: ignore[comparison-overlap]
    assert logging_set == [True]
