"""Cookies a run sends, each scoped to the hosts allowed to see it."""

import httpx

from uyecat.settings import (
    BandcampSettings,
)

# Configured cookies may hold a session: listings and redirects lead to foreign domains.
_USER_COOKIE_DOMAIN = ".bandcamp.com"


def _cookie_pairs(value: str | dict[str, str]) -> dict[str, str]:
    """Normalise the configured cookies to a mapping of names to values."""
    if isinstance(value, dict):
        return {
            str(name).strip(): str(contents)
            for name, contents in value.items()
            if str(name).strip()
        }
    pairs: dict[str, str] = {}
    for part in value.split(";"):
        name, separator, contents = part.partition("=")
        if separator and name.strip():
            pairs[name.strip()] = contents.strip()
    return pairs


def build_cookies(settings: BandcampSettings) -> httpx.Cookies:
    """Build the configured cookies, plus the empty ``identity`` the search page asks for."""
    cookies = httpx.Cookies()
    pairs = _cookie_pairs(settings.cookies)
    for name, value in pairs.items():
        cookies.set(name, value, domain=_USER_COOKIE_DOMAIN)
    # Without any identity cookie, search answers 200 with a challenge page.
    if "identity" not in pairs:
        cookies.set("identity", "", domain="bandcamp.com", path="/search")
    return cookies
