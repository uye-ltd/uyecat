"""Barcode comparison keys. Pure, so the catalog stage reuses the same rule as the scrapers."""

# EAN-8 is the shortest barcode in use, ITF-14 the longest.
_MIN_DIGITS = 8
_MAX_DIGITS = 14


def normalize_barcode(value: str) -> str | None:
    """Digits only with leading zeros stripped, so UPC-12 and EAN-13 compare equal.

    Spaces and hyphens are dropped. ``None`` when the value is empty or is not a barcode:
    any other character, or fewer than 8 / more than 14 digits.
    """
    digits = "".join(char for char in value if char not in " -")
    if not digits.isascii() or not digits.isdigit():
        return None
    if not _MIN_DIGITS <= len(digits) <= _MAX_DIGITS:
        return None
    return digits.lstrip("0") or None
