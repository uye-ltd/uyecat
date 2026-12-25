"""Who may call the API: a token of the realm with the role, or the local demo user."""

from typing import Any

import pytest
from pydantic import ValidationError

from tests.api.world import (
    API,
    World,
    api_settings,
    build_app,
    serving,
)
from uyemanager.api.dev_auth import (
    safe_next,
)
from uyemanager.core.settings import (
    KeycloakSettings,
    ServerSettings,
)


async def test_a_token_of_the_realm_with_the_role_is_let_in(world: World) -> None:
    async with serving(build_app(world), world.realm.token()) as client:
        response = await client.get(f"{API}/me")

    assert response.json() == {"username": "someone", "roles": ["editor"]}
    assert world.realm.requests == ["http://keycloak:8080/realms/uye/protocol/openid-connect/certs"]


async def test_every_route_of_the_api_needs_a_login(world: World) -> None:
    application = build_app(world)
    paths = application.openapi()["paths"]
    calls = [
        (method, path.replace("{job_id}", "0" * 32))
        for path, item in paths.items()
        for method in item
        if path.startswith(API)
    ]

    async with serving(application) as client:
        answers = [await client.request(method, path) for method, path in calls]

    assert len(calls) > 15
    assert {answer.status_code for answer in answers} == {401}
    assert answers[0].headers["www-authenticate"] == "Bearer"
    assert answers[0].headers["content-type"] == "application/problem+json"
    assert answers[0].json()["code"] == "login_required"


@pytest.mark.parametrize(
    "changes",
    [
        {"exp": 1_000_000},
        {"aud": "another-api"},
        {"azp": "another-client"},
        {"typ": "ID"},
        {"iss": "https://elsewhere.test/realms/uye"},
        {"sub": None},
        {"key": "foreign"},
        {"kid": "unknown"},
    ],
    ids=str,
)
async def test_a_token_that_does_not_hold_is_refused(world: World, changes: dict[str, Any]) -> None:
    async with serving(build_app(world), world.realm.token(**changes)) as client:
        response = await client.get(f"{API}/me")

    assert response.status_code == 401


@pytest.mark.parametrize("header", ["Bearer nonsense", "Basic abc", "Bearer"])
async def test_a_header_that_is_no_token_is_refused(world: World, header: str) -> None:
    async with serving(build_app(world)) as client:
        response = await client.get(f"{API}/me", headers={"Authorization": header})

    assert response.status_code == 401


@pytest.mark.parametrize("roles", [[], ["viewer"], "editor", None])
async def test_a_login_without_the_role_is_forbidden(world: World, roles: object) -> None:
    async with serving(build_app(world), world.realm.token(roles=roles)) as client:
        response = await client.get(f"{API}/overview")

    assert (response.status_code, response.json()["code"]) == (403, "editor_required")


async def test_a_realm_that_is_away_is_not_the_callers_fault(world: World) -> None:
    world.realm.down = True

    async with serving(build_app(world), world.realm.token()) as client:
        response = await client.get(f"{API}/me")

    assert (response.status_code, response.json()["code"]) == (503, "identity_unavailable")


async def test_the_demo_user_signs_in_without_a_password(world: World) -> None:
    async with serving(build_app(world, environment="development", dev_user="Demo")) as client:
        login = await client.get("/auth/login?next=/jobs")
        me = await client.get(f"{API}/me")
        foreign = await client.post(
            f"{API}/catalog/build", headers={"Sec-Fetch-Site": "cross-site"}
        )
        foreign_logout = await client.post("/auth/logout", headers={"Sec-Fetch-Site": "cross-site"})
        logout = await client.post("/auth/logout")
        after = await client.get(f"{API}/me")

    assert (login.status_code, login.headers["location"]) == (303, "/jobs")
    assert me.json() == {"username": "Demo", "roles": ["editor"]}
    assert (foreign.status_code, foreign.json()["code"]) == (403, "cross_site")
    assert (foreign_logout.status_code, logout.status_code, after.status_code) == (403, 204, 401)


async def test_the_demo_routes_exist_only_with_a_demo_user(world: World) -> None:
    async with serving(build_app(world)) as client:
        login = await client.get("/auth/login")
        cookie = await client.get(f"{API}/me", headers={"Cookie": "uyecat_dev_session=demo"})

    assert (login.status_code, cookie.status_code) == (404, 401)


def test_the_demo_user_is_refused_in_production() -> None:
    with pytest.raises(ValidationError, match="must not be set in production"):
        api_settings(environment="production", dev_user="demo")


def test_production_is_what_the_settings_assume(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("UYECAT_API_ENVIRONMENT", raising=False)
    monkeypatch.setenv("UYECAT_API_DEV_USER", "demo")

    with pytest.raises(ValidationError):
        ServerSettings(_env_file=None)  # type: ignore[call-arg]


def test_a_realm_needs_both_of_its_addresses() -> None:
    with pytest.raises(ValidationError, match="or neither"):
        KeycloakSettings(_env_file=None, issuer="https://auth.test/realms/x")  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("asked", "given"),
    [
        ("/jobs?q=a%20b", "/jobs?q=a%20b"),
        (None, "/"),
        ("https://elsewhere.test", "/"),
        ("//elsewhere.test", "/"),
        ("/%2F%2Felsewhere.test", "/"),
        ("/a\\b", "/"),
        ("/auth/login", "/"),
        ("/" + "a" * 3000, "/"),
        ("/%2525252525252F", "/"),
    ],
)
def test_the_login_returns_only_to_a_page_of_the_site(asked: str | None, given: str) -> None:
    assert safe_next(asked) == given
