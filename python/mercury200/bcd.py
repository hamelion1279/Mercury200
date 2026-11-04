"""BCD helpers.

The Mercury-200 keeps every numeric field in packed BCD: the byte ``0x23``
means the decimal digits ``23``. The original Go code formatted numbers with
``%x`` and parsed them back with base 16, which silently corrupts any value
whose decimal representation contains ``A``-``F`` (13:00 -> ``0x13`` -> 19).
Everything here goes through proper BCD conversion instead.
"""

from __future__ import annotations

from decimal import Decimal

_DIGITS = "0123456789"


def to_bcd(value: int, digits: int = 2) -> bytes:
    """Encode a non-negative integer as ``digits`` BCD digits (padded).

    >>> to_bcd(13, 2)
    b'\\x13'
    >>> to_bcd(2345, 4)
    b'\\x23\\x45'
    """
    if digits % 2:
        raise ValueError("digits must be even, got %d" % digits)
    if value < 0:
        raise ValueError("value must not be negative, got %d" % value)
    if value >= 10**digits:
        raise ValueError("value %d does not fit into %d BCD digits" % (value, digits))
    text = str(value).zfill(digits)
    return bytes(int(text[i : i + 2], 16) for i in range(0, digits, 2))


def from_bcd(data: bytes) -> int:
    """Decode packed BCD bytes into an integer.

    >>> from_bcd(b"\\x13")
    13
    >>> from_bcd(b"\\x23\\x45")
    2345
    """
    text = data.hex()
    if any(char not in _DIGITS for char in text):
        raise ValueError("not a BCD sequence: %s" % data.hex(" "))
    return int(text) if text else 0


def from_bcd_scaled(data: bytes, scale: int) -> Decimal:
    """Decode BCD bytes and divide by ``10 ** scale`` without float drift.

    >>> from_bcd_scaled(b"\\x06\\x84\\x92", 2)
    Decimal('684.92')
    """
    return Decimal(from_bcd(data)) / (10**scale)


def to_bcd_scaled(value: Decimal | float | int, scale: int, digits: int) -> bytes:
    """Inverse of :func:`from_bcd_scaled`."""
    scaled = int(Decimal(str(value)) * (10**scale))
    return to_bcd(scaled, digits)
