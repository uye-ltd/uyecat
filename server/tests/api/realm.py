"""A Keycloak realm in memory: it signs access tokens and serves its keys."""

import json
import time
from dataclasses import dataclass, field
from functools import cache
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, generate_private_key

from uyemanager.core.settings import (
    KeycloakSettings,
)
from uyemanager.infra.keycloak import (
    KeycloakVerifier,
)

ISSUER = "https://auth.example.test/realms/uye"
SETTINGS = KeycloakSettings(
    _env_file=None,  # type: ignore[call-arg]
    issuer=ISSUER,
    internal_url="http://keycloak:8080/realms/uye",
)


@cache
def signing_key(name: str) -> RSAPrivateKey:  # noqa: ARG001
    """Create each named key once: RSA keys are slow to generate."""
    return generate_private_key(public_exponent=65537, key_size=2048)


@dataclass
class FakeRealm:
    down: bool = False
    requests: list[str] = field(default_factory=list)

    def token(self, *, key: str = "key-1", kid: str = "key-1", **changes: object) -> str:
        """Issue an editor's access token; None removes a claim, `key` signs with a foreign one."""
        now = int(time.time())
        claims: dict[str, object] = {
            "iss": ISSUER,
            "aud": "uyecat-api",
            "azp": "uyecat",
            "typ": "Bearer",
            "sub": "subject-1",
            "iat": now,
            "exp": now + 300,
            "preferred_username": "someone",
            "roles": ["editor"],
            **changes,
        }
        return jwt.encode(
            {name: value for name, value in claims.items() if value is not None},
            signing_key(key),
            algorithm="RS256",
            headers={"kid": kid},
        )

    def verifier(self) -> KeycloakVerifier:
        transport = httpx.MockTransport(self._respond)
        return KeycloakVerifier(SETTINGS, httpx.AsyncClient(transport=transport))

    def _respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        if self.down:
            raise httpx.ConnectError("down", request=request)
        jwk: dict[str, Any] = json.loads(
            jwt.algorithms.RSAAlgorithm.to_jwk(signing_key("key-1").public_key())
        )
        return httpx.Response(200, json={"keys": [jwk | {"kid": "key-1", "use": "sig"}]})
