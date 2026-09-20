"""PKCE primitives, checked against RFC 7636."""

import base64
import hashlib
import re
from urllib.parse import parse_qs, urlsplit

from spotify_scraper.infrastructure.spotify import pkce

# RFC 7636 appendix B.
RFC_VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
RFC_CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"

UNRESERVED = re.compile(r"^[A-Za-z0-9\-._~]+$")
MIN_LEN, MAX_LEN = 43, 128


def test_the_verifier_length_is_within_the_spec() -> None:
    verifier = pkce.generate_challenge().verifier

    assert MIN_LEN <= len(verifier) <= MAX_LEN


def test_the_verifier_uses_only_unreserved_characters() -> None:
    assert UNRESERVED.match(pkce.generate_challenge().verifier)


def test_the_challenge_is_the_s256_of_the_verifier() -> None:
    challenge = pkce.generate_challenge()

    digest = hashlib.sha256(challenge.verifier.encode("ascii")).digest()
    expected = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    assert challenge.challenge == expected


def test_the_s256_transform_matches_the_rfc_vector() -> None:
    digest = hashlib.sha256(RFC_VERIFIER.encode("ascii")).digest()

    assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == RFC_CHALLENGE


def test_the_challenge_carries_no_padding() -> None:
    challenge = pkce.generate_challenge()

    assert "=" not in challenge.challenge
    assert "=" not in challenge.verifier


def test_each_challenge_is_fresh() -> None:
    made = [pkce.generate_challenge() for _ in range(20)]

    assert len({c.verifier for c in made}) == 20
    assert len({c.state for c in made}) == 20


def test_the_authorize_url_carries_everything_spotify_needs() -> None:
    challenge = pkce.generate_challenge()

    url = pkce.authorize_url(
        "client-123",
        "http://127.0.0.1:8888/callback",
        ["user-library-read", "user-follow-read"],
        challenge,
    )

    query = parse_qs(urlsplit(url).query)
    assert url.startswith(pkce.AUTHORIZE_URL)
    assert query["client_id"] == ["client-123"]
    assert query["response_type"] == ["code"]
    assert query["redirect_uri"] == ["http://127.0.0.1:8888/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"] == [challenge.challenge]
    assert query["state"] == [challenge.state]
    assert query["scope"] == ["user-follow-read user-library-read"]


def test_the_verifier_never_leaves_the_client() -> None:
    challenge = pkce.generate_challenge()

    url = pkce.authorize_url("c", "http://127.0.0.1:8888/callback", ["s"], challenge)

    assert challenge.verifier not in url
