"""Validating what the Web API answered."""

from typing import Any

from pydantic import BaseModel, ValidationError

from uyecat.infra.spotify.errors import SpotifyApiError


def parse[S: BaseModel](schema: type[S], payload: dict[str, Any], endpoint: str) -> S:
    """Validate a response; an unexpected shape is an API error, not a crash."""
    try:
        return schema.model_validate(payload)
    except ValidationError as exc:
        fields = ", ".join(".".join(map(str, error["loc"])) for error in exc.errors())
        raise SpotifyApiError(200, f"unexpected response shape: {fields}", endpoint) from exc
