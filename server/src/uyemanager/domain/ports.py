"""Ports of the manager alone; those the sources share are in ``uyecat.domain.ports``."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Kept:
    """How many rows a reset carried across."""

    logins: int = 0
    decisions: int = 0
    settings: int = 0
    # Favourites, hidden entries, notes and tags, a row for each record.
    own: int = 0


class ResetStash(Protocol):
    """Keeps what cannot be collected again while the schemas are dropped and recreated."""

    async def stash(self) -> None:
        """Copy logins, match decisions and settings to a safe place. Tables may not exist yet."""
        ...

    async def restore(self) -> Kept:
        """Put the copy back where rows are missing, and drop it. Keeps it on any failure."""
        ...
