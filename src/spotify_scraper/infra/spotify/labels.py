"""Spotify label-search syntax and opt-in message."""

UNDOCUMENTED_LABEL_FILTER = (
    "`label:` is not in Spotify's OpenAPI schema, so this command relies on undocumented "
    "behaviour that may change without notice. Set SPOTIFY_SCRAPER_ALLOW_UNDOCUMENTED=true "
    "to use it anyway"
)


def label_query(label: str, years: tuple[int, int] | None = None) -> str:
    """Build the search query for a label, optionally narrowed to a span of years.

    ``label:`` is absent from Spotify's OpenAPI schema — see ``docs/spotify_api.md``. The
    quotes matter: without them a multi-word label is read as separate terms.
    """
    escaped = label.replace('"', "")
    query = f'label:"{escaped}"'
    if years is None:
        return query
    start, end = years
    span = str(start) if start == end else f"{start}-{end}"
    return f"{query} year:{span}"
