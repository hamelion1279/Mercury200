"""CRC-16/MODBUS as used by the Mercury-200 meter.

Python port of ``crc16/crc16.go``. The algorithm is the reflected CRC-16 with
polynomial 0xA001 and initial value 0xFFFF; the meter puts the **low byte of
the CRC first** on the wire.
"""

from __future__ import annotations

POLY: int = 0xA001
INIT: int = 0xFFFF


def _build_table() -> tuple[int, ...]:
    table: list[int] = []
    for index in range(256):
        crc = index
        for _ in range(8):
            crc = (crc >> 1) ^ POLY if crc & 1 else crc >> 1
        table.append(crc & 0xFFFF)
    return tuple(table)


#: Lookup table identical to ``crc16.MbTable`` in the Go implementation.
MB_TABLE: tuple[int, ...] = _build_table()


def checksum(data: bytes) -> int:
    """Return the CRC-16/MODBUS of ``data`` as an integer."""
    crc = INIT
    for byte in data:
        crc = ((crc >> 8) ^ MB_TABLE[(byte ^ crc) & 0xFF]) & 0xFFFF
    return crc


def crc_bytes(data: bytes) -> bytes:
    """Return the CRC of ``data`` in wire order (low byte first)."""
    return checksum(data).to_bytes(2, "little")
