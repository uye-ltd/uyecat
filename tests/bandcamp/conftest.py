from datetime import UTC, datetime
from pathlib import Path

from uyecat.domain.bandcamp import BandcampDocument

FIXTURES = Path(__file__).parents[1] / "fixtures" / "bandcamp"
FROZEN_NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def load(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text()


def load_json(name: str) -> str:
    return (FIXTURES / f"{name}.json").read_text()


def document(name: str, url: str = "https://label.example.com") -> BandcampDocument:
    return BandcampDocument(
        url=url,
        body=load(name),
        content_type="text/html",
        fetched_at=FROZEN_NOW,
    )
