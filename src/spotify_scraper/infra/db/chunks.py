"""Splitting bulk writes so a statement stays under PostgreSQL's bind-parameter ceiling.

A multi-row INSERT sends one parameter per column per row, and the wire protocol allows
32767 of them. Six columns is enough to hit that at ~5.5k rows, which a single saved-album
page of tracks reaches, so anything sized by its input is chunked here rather than hoping.
"""

from collections.abc import Iterator, Sequence

# Well below the ceiling even for the widest row we write.
INSERT_CHUNK = 500


def chunked[T](rows: Sequence[T], size: int = INSERT_CHUNK) -> Iterator[Sequence[T]]:
    for start in range(0, len(rows), size):
        yield rows[start : start + size]
