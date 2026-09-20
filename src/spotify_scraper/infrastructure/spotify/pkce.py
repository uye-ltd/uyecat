"""PKCE primitives for the Authorization Code flow (RFC 7636)."""

import base64
import hashlib
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"

# RFC 7636 allows 43-128 characters; 64 random bytes lands comfortably inside that.
_VERIFIER_BYTES = 64


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


@dataclass(frozen=True, slots=True)
class PkceChallenge:
    verifier: str
    challenge: str
    state: str


def generate_challenge() -> PkceChallenge:
    """Create a fresh verifier, its S256 challenge, and an anti-forgery state."""
    verifier = _b64url(secrets.token_bytes(_VERIFIER_BYTES))
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return PkceChallenge(
        verifier=verifier, challenge=_b64url(digest), state=_b64url(secrets.token_bytes(24))
    )


def authorize_url(
    client_id: str,
    redirect_uri: str,
    scopes: list[str],
    challenge: PkceChallenge,
) -> str:
    """Build the consent URL the user opens in a browser."""
    query = urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "code_challenge_method": "S256",
            "code_challenge": challenge.challenge,
            "state": challenge.state,
            "scope": " ".join(sorted(scopes)),
        }
    )
    return f"{AUTHORIZE_URL}?{query}"
