import pytest

from uyemanager.domain.barcodes import (
    normalize_barcode,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("5099902988023", "5099902988023"),
        ("0042284629529", "42284629529"),
        ("042284629529", "42284629529"),
        ("5 099902 988023", "5099902988023"),
        ("0-42284-62952-9", "42284629529"),
        ("96385743", "96385743"),
        ("", None),
        ("   ", None),
        ("0000000000000", None),
        ("ABC123", None),
        ("50999029880X3", None),
        ("1234567", None),
        ("123456789012345", None),
        ("\uff15\uff10\uff19\uff19\uff19\uff10\uff12\uff19\uff18\uff18\uff10\uff12\uff13", None),
    ],
)
def test_normalize_barcode(value: str, expected: str | None) -> None:
    assert normalize_barcode(value) == expected


def test_upc12_and_ean13_compare_equal() -> None:
    assert normalize_barcode("042284629529") == normalize_barcode("0042284629529")
