"""Wire format of the Mercury-200 protocol.

Frame layout (everything is little-endian on the byte level only)::

    request : 00 | addr(3) | cmd(1) | [payload] | crc_lo | crc_hi
    response: 00 | addr(3) | cmd(1) | [data]    | crc_lo | crc_hi

The network address is the plain decimal address of the meter written as a
24-bit big-endian number (266608 -> ``04 11 70``).
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Final

from .bcd import from_bcd, from_bcd_scaled, to_bcd
from .crc16 import crc_bytes
from .errors import CRCError, UnexpectedResponse
from .types import (
    DisplayIntervals,
    Energy,
    Instants,
    MeterTime,
    TariffsDisplayOptions,
)

HEADER_LEN: Final = 5
CRC_LEN: Final = 2
ADDRESS_LEN: Final = 3

#: The meter answers a write command with a bare acknowledgement frame.
ACK_LEN: Final = HEADER_LEN + CRC_LEN


class Cmd:
    """Command codes (hex, as in the vendor documentation)."""

    SET_TIME = 0x02
    SET_POWER_LIMIT = 0x03
    SET_ENERGY_LIMIT = 0x04
    SET_SEASON_SWITCH = 0x05
    SET_MANUAL_CORRECTION = 0x06
    SET_IMP_OUTPUT = 0x07
    SET_TARIFFS_DISPLAY = 0x09
    SET_TARIFFS_COUNT = 0x0A
    SET_DISPLAY_INTERVALS = 0x0D
    SET_HOLIDAYS = 0x10

    GET_TIME = 0x21
    GET_POWER_LIMIT = 0x22
    GET_ENERGY_LIMIT = 0x23
    GET_SEASON_SWITCH = 0x24
    GET_MANUAL_CORRECTION = 0x25
    GET_ENERGY_FROM_RESET = 0x27
    GET_VERSION = 0x28
    GET_BATTERY_VOLTAGE = 0x29
    GET_TARIFFS_DISPLAY = 0x2A
    GET_LAST_TURN_OFF = 0x2B
    GET_LAST_TURN_ON = 0x2C
    GET_IMP_OUTPUT = 0x2D
    GET_TARIFFS_COUNT = 0x2E
    GET_SERIAL = 0x2F
    GET_HOLIDAYS = 0x30
    GET_ENERGY_AT_MONTH_START = 0x32
    GET_LAST_OPENED = 0x61
    GET_LAST_CLOSED = 0x62
    GET_INSTANTS = 0x63
    GET_PRODUCTION_DATE = 0x66
    GET_DISPLAY_INTERVALS = 0x67


#: How many payload bytes every answer carries (used to size the read).
RESPONSE_DATA_LEN: Final[dict[int, int]] = {
    Cmd.SET_TIME: 0,
    Cmd.SET_POWER_LIMIT: 0,
    Cmd.SET_ENERGY_LIMIT: 0,
    Cmd.SET_SEASON_SWITCH: 0,
    Cmd.SET_MANUAL_CORRECTION: 0,
    Cmd.SET_IMP_OUTPUT: 0,
    Cmd.SET_TARIFFS_DISPLAY: 0,
    Cmd.SET_TARIFFS_COUNT: 0,
    Cmd.SET_DISPLAY_INTERVALS: 0,
    Cmd.SET_HOLIDAYS: 0,
    Cmd.GET_TIME: 7,
    Cmd.GET_POWER_LIMIT: 2,
    Cmd.GET_ENERGY_LIMIT: 2,
    Cmd.GET_SEASON_SWITCH: 1,
    Cmd.GET_MANUAL_CORRECTION: 1,
    Cmd.GET_ENERGY_FROM_RESET: 16,
    Cmd.GET_VERSION: 6,
    Cmd.GET_BATTERY_VOLTAGE: 2,
    Cmd.GET_TARIFFS_DISPLAY: 1,
    Cmd.GET_LAST_TURN_OFF: 7,
    Cmd.GET_LAST_TURN_ON: 7,
    Cmd.GET_IMP_OUTPUT: 1,
    Cmd.GET_TARIFFS_COUNT: 1,
    Cmd.GET_SERIAL: 4,
    Cmd.GET_HOLIDAYS: 16,
    Cmd.GET_ENERGY_AT_MONTH_START: 16,
    Cmd.GET_LAST_OPENED: 7,
    Cmd.GET_LAST_CLOSED: 7,
    Cmd.GET_INSTANTS: 7,
    Cmd.GET_PRODUCTION_DATE: 3,
    Cmd.GET_DISPLAY_INTERVALS: 4,
}


def build_request(net_address: int, code: int, payload: bytes = b"") -> bytes:
    """Assemble a complete request frame with its CRC."""
    if not 0 <= net_address <= 0xFFFFFF:
        raise ValueError("net address must fit into 3 bytes: %r" % net_address)
    frame = bytes([0x00]) + net_address.to_bytes(ADDRESS_LEN, "big") + bytes([code]) + payload
    return frame + crc_bytes(frame)


def expected_length(code: int) -> int:
    """Total length (header + data + crc) of the answer to ``code``."""
    try:
        return HEADER_LEN + RESPONSE_DATA_LEN[code] + CRC_LEN
    except KeyError:
        raise ValueError("unknown command code 0x%02X" % code) from None


def parse_response(
    raw: bytes,
    net_address: int,
    code: int,
    data_len: int | None = None,
) -> bytes:
    """Validate an answer frame and return its payload.

    Raises :class:`~mercury200.errors.UnexpectedResponse` when the frame does
    not belong to the request and :class:`~mercury200.errors.CRCError` when the
    checksum does not match.
    """
    if data_len is None:
        data_len = RESPONSE_DATA_LEN.get(code, 0)
    total = HEADER_LEN + data_len + CRC_LEN

    if len(raw) != total:
        raise UnexpectedResponse(
            "expected %d bytes for command 0x%02X, got %d (%s)"
            % (total, code, len(raw), raw.hex(" "))
        )
    if raw[0] != 0x00:
        raise UnexpectedResponse("bad leading byte 0x%02X" % raw[0])

    got_address = int.from_bytes(raw[1:4], "big")
    if got_address != net_address:
        raise UnexpectedResponse(
            "answer from meter %d, expected %d" % (got_address, net_address)
        )

    if raw[4] != code:
        raise UnexpectedResponse(
            "answer to command 0x%02X, expected 0x%02X" % (raw[4], code)
        )

    if crc_bytes(raw[:-CRC_LEN]) != raw[-CRC_LEN:]:
        raise CRCError("CRC mismatch in frame %s" % raw.hex(" "))

    return raw[HEADER_LEN:-CRC_LEN]


# --------------------------------------------------------------------------
# payload encoders
# --------------------------------------------------------------------------


def encode_time(moment: dt.datetime) -> bytes:
    """Encode a datetime as the 7-byte payload used by the meter.

    The meter counts weekdays from 1 (Monday) to 7 (Sunday).
    """
    weekday = moment.isoweekday()
    return (
        to_bcd(weekday, 2)
        + to_bcd(moment.hour, 2)
        + to_bcd(moment.minute, 2)
        + to_bcd(moment.second, 2)
        + to_bcd(moment.day, 2)
        + to_bcd(moment.month, 2)
        + to_bcd(moment.year % 100, 2)
    )


def encode_limit(value: int, digits: int = 4) -> bytes:
    """Encode a limit as BCD (the meter stores power limits in tens of watts)."""
    return to_bcd(int(value), digits)


def encode_holidays(dates: list[dt.date], per_page: int = 8, pages: int = 2) -> list[bytes]:
    """Split a holiday list into the meter's fixed-size pages.

    Every page carries ``per_page`` (day, month) BCD pairs padded with 0xFF.
    """
    if len(dates) > per_page * pages:
        raise ValueError("the meter keeps at most %d holidays" % (per_page * pages))

    payload: list[int] = []
    for date in dates:
        payload.extend(to_bcd(date.day, 2))
        payload.extend(to_bcd(date.month, 2))

    page_bytes = per_page * 2
    padding = (-len(payload)) % page_bytes
    payload.extend([0xFF] * padding)
    if not payload:  # an empty list still has to be written as one blank page
        payload = [0xFF] * page_bytes

    chunks = [payload[i : i + page_bytes] for i in range(0, len(payload), page_bytes)]
    return [bytes(chunk) + bytes([index]) for index, chunk in enumerate(chunks)]


# --------------------------------------------------------------------------
# payload decoders
# --------------------------------------------------------------------------


def decode_time(data: bytes) -> MeterTime:
    """Decode the 7-byte clock payload.

    A weekday byte outside 1..7 means "event never happened".
    """
    weekday = from_bcd(data[0:1])
    if not 1 <= weekday <= 7:
        return MeterTime(moment=None, weekday=None)
    try:
        moment = dt.datetime(
            2000 + from_bcd(data[6:7]),
            from_bcd(data[5:6]),
            from_bcd(data[4:5]),
            from_bcd(data[1:2]),
            from_bcd(data[2:3]),
            from_bcd(data[3:4]),
        )
    except ValueError:
        # A fresh meter may hold 00.00.00 00:00:00 in its event log.
        return MeterTime(moment=None, weekday=None)
    return MeterTime(moment=moment, weekday=weekday)


def decode_energy(data: bytes) -> Energy:
    """Decode four tariffs of 4 BCD bytes each (3 integer + 1 fractional)."""
    if len(data) != 16:
        raise ValueError("energy payload must be 16 bytes, got %d" % len(data))
    return Energy(
        *(from_bcd_scaled(data[i : i + 4], 2) for i in range(0, 16, 4))  # type: ignore[arg-type]
    )


def decode_instants(data: bytes) -> Instants:
    """Decode voltage (0.1 V), current (0.1 A) and active power (W)."""
    if len(data) != 7:
        raise ValueError("instants payload must be 7 bytes, got %d" % len(data))
    voltage = from_bcd(data[0:2]) / 10
    current = from_bcd(data[2:4]) / 10
    power = float(from_bcd(data[4:7]))
    return Instants(voltage=voltage, current=current, power=power)


def decode_version(data: bytes) -> tuple[str, str]:
    """Return ``(version, build_date)`` from the 6-byte version payload."""
    version = "%x.%x.%x" % (data[0], data[1], data[2])
    build = "%02d.%02d.%02d" % (from_bcd(data[3:4]), from_bcd(data[4:5]), from_bcd(data[5:6]))
    return version, build


def decode_production_date(data: bytes) -> str:
    return "%02d.%02d.%02d" % (from_bcd(data[0:1]), from_bcd(data[1:2]), from_bcd(data[2:3]))


def decode_battery_voltage(data: bytes) -> float:
    return from_bcd(data[0:1]) + from_bcd(data[1:2]) / 10


def decode_serial(data: bytes) -> str:
    return str(from_bcd(data))


def decode_limit(data: bytes) -> int:
    return from_bcd(data)


def decode_display_intervals(data: bytes) -> DisplayIntervals:
    return DisplayIntervals(data[0], data[1], data[2], data[3])


def decode_tariffs_display(data: bytes) -> TariffsDisplayOptions:
    return TariffsDisplayOptions.from_byte(data[0])


def decode_holidays(data: bytes) -> list[tuple[int, int]]:
    """Return the ``(day, month)`` pairs of one holidays page."""
    result: list[tuple[int, int]] = []
    for offset in range(0, len(data) - 1, 2):
        day_raw, month_raw = data[offset], data[offset + 1]
        if day_raw == 0xFF or month_raw == 0xFF:  # end of the calendar
            break
        result.append((from_bcd(bytes([day_raw])), from_bcd(bytes([month_raw]))))
    return result


def decode_energy_total(data: bytes) -> Decimal:
    return decode_energy(data).total
