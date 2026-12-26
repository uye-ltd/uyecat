"""The client of ``POST /messages`` against a mocked service."""

import json
import logging
from uuid import UUID

import httpx
import pytest
import respx

from uyemanager.infra.alerter import (
    open_alerter,
)
from uyemanager.jobs.notices import (
    OutgoingMessage,
)
from uyemanager.jobs.outbox import (
    MessageDeferredError,
    MessageRefusedError,
)

URL = "http://alerter.test"
SECRET = "made-up-secret-0123456789"
MESSAGE = OutgoingMessage(UUID(int=7), "Title", "Body", "/jobs/1", True, 1)


async def deliver(message: OutgoingMessage = MESSAGE, *, web_url: str = "") -> None:
    async with open_alerter(URL, SECRET, web_url=web_url) as messenger:
        await messenger.deliver(message)


@respx.mock
@pytest.mark.parametrize(
    ("web_url", "link"),
    [("", None), ("https://web.test/", "https://web.test/jobs/1")],
)
async def test_a_message_is_posted_with_the_secret(web_url: str, link: str | None) -> None:
    route = respx.post(f"{URL}/messages").respond(200, json={"status": "sent"})

    await deliver(web_url=web_url)

    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {SECRET}"
    body = json.loads(request.content)
    expected = {"key": MESSAGE.id.hex, "title": "Title", "text": "Body", "silent": True}
    assert body == (expected | {"url": link} if link else expected)


@respx.mock
@pytest.mark.parametrize("status", [400, 413, 422])
async def test_a_refusal_is_for_good(status: int) -> None:
    respx.post(f"{URL}/messages").respond(status)

    with pytest.raises(MessageRefusedError, match=str(status)):
        await deliver()


@respx.mock
@pytest.mark.parametrize(
    ("response", "said", "retry_after"),
    [
        (httpx.Response(401), "secret", None),
        (httpx.Response(404), "takes no messages", None),
        (httpx.Response(502), "502", None),
        (httpx.Response(503, headers={"Retry-After": "90"}), "503", 90.0),
        (httpx.ConnectError("refused"), "did not answer", None),
        (httpx.ReadTimeout("slow"), "did not answer", None),
    ],
)
async def test_anything_else_is_tried_again_and_names_nothing_secret(
    response: httpx.Response | Exception,
    said: str,
    retry_after: float | None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    route = respx.post(f"{URL}/messages")
    if isinstance(response, Exception):
        route.mock(side_effect=response)
    else:
        route.mock(return_value=response)

    with pytest.raises(MessageDeferredError, match=said) as caught:
        await deliver()

    assert caught.value.retry_after == retry_after
    assert URL not in str(caught.value)
    assert SECRET not in str(caught.value) + caplog.text
