"""Messages to the user through ``POST /messages`` of the tg-alerter service."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

import httpx

from uyemanager.jobs.notices import (
    OutgoingMessage,
)
from uyemanager.jobs.outbox import (
    MessageDeferredError,
    MessageRefusedError,
)

# Shorter than the time a stopping worker is given.
_TIMEOUT: Final = 5.0
# The body will not be taken another time either. Anything else, a wrong secret included, is for
# the operator to put right, after which the message goes through.
_REFUSALS: Final = frozenset({400, 413, 422})


class AlerterMessenger:
    """Errors say what went wrong in our own words, without an address or a secret."""

    def __init__(self, client: httpx.AsyncClient, *, web_url: str) -> None:
        self._client = client
        self._web_url = web_url.rstrip("/")

    async def deliver(self, message: OutgoingMessage) -> None:
        body = {
            "key": message.id.hex,
            "title": message.title,
            "text": message.body,
            "silent": message.silent,
        }
        if self._web_url and message.path:
            body["url"] = f"{self._web_url}{message.path}"
        try:
            response = await self._client.post("/messages", json=body)
        except httpx.HTTPError:
            raise MessageDeferredError("tg-alerter did not answer") from None
        status = response.status_code
        if response.is_success:
            return
        said = f"tg-alerter answered {status}"
        if status in _REFUSALS:
            raise MessageRefusedError(f"{said}: it does not take this message")
        if status == httpx.codes.UNAUTHORIZED:
            said += ": it does not take the secret"
        elif status == httpx.codes.NOT_FOUND:
            said += ": it takes no messages; is its secret set?"
        raise MessageDeferredError(said, _retry_after(response))


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After", "")
    return float(value) if value.isdigit() else None


@asynccontextmanager
async def open_alerter(url: str, secret: str, *, web_url: str) -> AsyncIterator[AlerterMessenger]:
    """Keep one client to the service open; no proxy of the environment is used."""
    async with httpx.AsyncClient(
        base_url=url,
        headers={"Authorization": f"Bearer {secret}"},
        timeout=_TIMEOUT,
        trust_env=False,
    ) as client:
        yield AlerterMessenger(client, web_url=web_url)
