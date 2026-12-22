"""The one request both kinds of authorization make: a POST to the token endpoint."""

import asyncio
from collections.abc import Mapping
from typing import Any

import httpx
import structlog

from uyecat.core.settings import ApiSettings
from uyecat.infra.http.client import RETRIABLE_STATUS, Sleep, error_message
from uyecat.infra.spotify.client import retry_policy
from uyecat.infra.spotify.errors import SpotifyAuthError

log = structlog.get_logger(__name__)


async def request_token(
    http: httpx.AsyncClient,
    settings: ApiSettings,
    data: dict[str, str],
    *,
    headers: Mapping[str, str] | None = None,
    sleep: Sleep = asyncio.sleep,
) -> dict[str, Any]:
    """Return a response that carries an ``access_token``.

    Network failures and 5xx are retried: a long run renews its token every hour, and one
    lost packet must not end it.
    """
    policy = retry_policy(settings)
    attempt = 0
    while True:
        try:
            response = await http.post(settings.token_url, data=data, headers=headers)
        except httpx.HTTPError as exc:
            if attempt == policy.max_retries:
                raise SpotifyAuthError(f"token request failed: {exc}") from exc
            reason = type(exc).__name__
        else:
            if response.status_code not in RETRIABLE_STATUS or attempt == policy.max_retries:
                return _payload(response)
            reason = str(response.status_code)
        log.warning("token request retry", reason=reason, attempt=attempt)
        await sleep(policy.delay(attempt))
        attempt += 1


def _payload(response: httpx.Response) -> dict[str, Any]:
    if response.status_code != httpx.codes.OK:
        raise SpotifyAuthError(
            f"token request rejected with {response.status_code}: {error_message(response)}"
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise SpotifyAuthError("token response was not JSON") from exc
    if not isinstance(payload, dict) or not payload.get("access_token"):
        raise SpotifyAuthError("token response contained no access_token")
    return payload
