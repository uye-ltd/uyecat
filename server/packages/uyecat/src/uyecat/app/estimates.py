"""What requests buy, for pricing a run before or while it is made."""

import math
from dataclasses import dataclass

# What one album costs once its ids are known: a twentieth of a batched `/albums` read, plus
# a quarter of a `/tracks` read of 50 ids when full tracks are asked for, at about 12 tracks
# an album. See `docs/spotify_api.md`.
REQUESTS_PER_ALBUM = 0.05
REQUESTS_PER_ALBUM_TRACKS = 0.25
TRACKS_PER_ALBUM = 12


@dataclass(frozen=True, slots=True)
class ReadRates:
    """How much one request brings back, as the settings have it."""

    album_page_size: int = 50
    # Whether albums and tracks are read in batches, or one to a request.
    batched: bool = True


DEFAULT_READ_RATES = ReadRates()


def estimate_label_requests(
    candidates: int, rates: ReadRates, *, search_requests: int, full_tracks: bool
) -> int:
    """Price a label scrape: the searches it walked, then every candidate read as an album."""
    rate = REQUESTS_PER_ALBUM if rates.batched else 1
    if full_tracks:
        rate += REQUESTS_PER_ALBUM_TRACKS if rates.batched else TRACKS_PER_ALBUM
    # Rounded first, or float noise on an exact product would add a request.
    return search_requests + math.ceil(round(candidates * rate, 6))
