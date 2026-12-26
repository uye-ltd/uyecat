"""Every host is a public one, so that no test asks a name server."""

from collections.abc import Sequence

import pytest

PUBLIC_ADDRESS = "93.184.215.14"


async def resolve_public(host: str) -> Sequence[str]:  # noqa: ARG001
    return [PUBLIC_ADDRESS]


def offline_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("uyecat.infra.bandcamp.client.resolve_host", resolve_public)
