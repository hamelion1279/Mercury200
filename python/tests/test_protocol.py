"""CRC, BCD and frame encoding/decoding."""

import datetime as dt
from decimal import Decimal

import pytest

from mercury200 import crc16, protocol as proto
from mercury200.bcd import from_bcd, from_bcd_scaled, to_bcd, to_bcd_scaled
from mercury200.errors import CRCError, UnexpectedResponse
from mercury200.types import DisplayIntervals, TariffsDisplayOptions

ADDRESS = 266608


def test_table_matches_modbus_reference():
    assert crc16.MB_TABLE[:4] == (0x0000, 0xC0C1, 0xC181, 0x0140)
    assert crc16.MB_TABLE[-1] == 0x4040


def test_known_modbus_vector():
    # canonical MODBUS request "01 03 00 00 00 01" -> CRC 84 0A
    assert crc16.crc_bytes(bytes.fromhex("010300000001")) == bytes.fromhex("840a")


def test_crc_is_low_byte_first():
    value = crc16.checksum(b"\x01\x02\x03")
    assert crc16.crc_bytes(b"\x01\x02\x03") == bytes([value & 0xFF, value >> 8])


def test_bcd_roundtrip():
    for value in (0, 7, 13, 59, 999, 266608, 99999999):
        digits = len(str(value)) + len(str(value)) % 2
        assert from_bcd(to_bcd(value, digits)) == value


def test_bcd_is_not_hex_formatting():
    """The Go version formatted 13 as hex and read it back as 19."""
    assert to_bcd(13, 2) == b"\x13"
    assert from_bcd(b"\x13") == 13
    assert int(str(13), 16) == 19  # the old, wrong behaviour: "13" parsed as hex


def test_bcd_rejects_overflow_and_negative():
    with pytest.raises(ValueError):
        to_bcd(100, 2)
    with pytest.raises(ValueError):
        to_bcd(-1, 2)


def test_bcd_scaled():
    assert from_bcd_scaled(b"\x06\x84\x92", 2) == Decimal("684.92")
    assert to_bcd_scaled(Decimal("684.92"), 2, 6) == b"\x06\x84\x92"


def test_request_frame_layout():
    frame = proto.build_request(ADDRESS, proto.Cmd.GET_INSTANTS)
    assert frame == bytes.fromhex("00041170 63".replace(" ", "")) + crc16.crc_bytes(
        bytes.fromhex("0004117063")
    )
    assert frame[0] == 0x00
    assert int.from_bytes(frame[1:4], "big") == ADDRESS
    assert frame[4] == proto.Cmd.GET_INSTANTS


def test_parse_response_happy_path():
    request = proto.build_request(ADDRESS, proto.Cmd.GET_TARIFFS_COUNT)
    answer = bytes([0x00]) + ADDRESS.to_bytes(3, "big") + bytes([proto.Cmd.GET_TARIFFS_COUNT, 0x02])
    answer += crc16.crc_bytes(answer)
    assert proto.parse_response(answer, ADDRESS, proto.Cmd.GET_TARIFFS_COUNT) == b"\x02"


def test_parse_response_rejects_broken_crc():
    answer = bytes([0x00]) + ADDRESS.to_bytes(3, "big") + bytes([proto.Cmd.GET_TARIFFS_COUNT, 0x02, 0x00, 0x00])
    with pytest.raises(CRCError):
        proto.parse_response(answer, ADDRESS, proto.Cmd.GET_TARIFFS_COUNT)


def test_parse_response_rejects_foreign_address():
    answer = bytes([0x00]) + (1234).to_bytes(3, "big") + bytes([proto.Cmd.GET_TARIFFS_COUNT, 0x02])
    answer += crc16.crc_bytes(answer)
    with pytest.raises(UnexpectedResponse):
        proto.parse_response(answer, ADDRESS, proto.Cmd.GET_TARIFFS_COUNT)


def test_parse_response_rejects_short_frame():
    with pytest.raises(UnexpectedResponse):
        proto.parse_response(b"\x00\x01\x02", ADDRESS, proto.Cmd.GET_INSTANTS)


def test_encode_decode_time_roundtrip():
    moment = dt.datetime(2026, 11, 4, 21, 37, 5)
    payload = proto.encode_time(moment)
    assert payload == bytes.fromhex("03213705041126")
    decoded = proto.decode_time(payload)
    assert decoded.moment == moment
    assert decoded.weekday == 3  # Wednesday
    assert decoded.available


def test_decode_time_of_never_happened_event():
    decoded = proto.decode_time(bytes.fromhex("00000000000000"))
    assert not decoded.available
    assert str(decoded) == "--:--"


def test_decode_energy():
    payload = bytes.fromhex("00068492" "00034265" "00000000" "00000000")
    energy = proto.decode_energy(payload)
    assert energy.t1 == Decimal("684.92")
    assert energy.t2 == Decimal("342.65")
    assert energy.total == Decimal("1027.57")


def test_decode_instants():
    payload = bytes.fromhex("2305" "0042" "000275")
    instants = proto.decode_instants(payload)
    assert instants.voltage == 230.5
    assert instants.current == 4.2
    assert instants.power == 275.0


def test_display_options_bit_order():
    options = TariffsDisplayOptions.from_byte(0b1000_0001)
    assert options.date and options.t1
    assert not options.time
    assert options.to_byte() == 0b1000_0001


def test_display_intervals_roundtrip():
    intervals = DisplayIntervals(10, 12, 5, 7)
    payload = bytes([10, 12, 5, 7])
    assert proto.decode_display_intervals(payload) == intervals


def test_holidays_paging():
    dates = [dt.date(2026, 1, 1), dt.date(2026, 3, 8)]
    pages = proto.encode_holidays(dates)
    assert len(pages) == 1
    assert proto.decode_holidays(pages[0][:16]) == [(1, 1), (8, 3)]


def test_holidays_limit():
    with pytest.raises(ValueError):
        proto.encode_holidays([dt.date(2026, 1, 1)] * 17)
