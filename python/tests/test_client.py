"""Round trip against the virtual meter: every command the client exposes."""

import datetime as dt
from decimal import Decimal

import pytest

from mercury200 import Mercury200Client
from mercury200.errors import ValidationError
from mercury200.simulator import VirtualMeter
from mercury200.transport import LoopbackTransport
from mercury200.types import DisplayIntervals, TariffsDisplayOptions


@pytest.fixture()
def client():
    meter = VirtualMeter()
    return Mercury200Client(LoopbackTransport(meter), net_address=meter.net_address)


def test_read_identity(client):
    assert client.get_version() == "1.4.2"
    assert client.get_build_date() == "12.06.19"
    assert client.get_serial() == "266608"
    assert client.get_production_date() == "21.03.19"
    assert 3.0 < client.get_battery_voltage() < 4.0


def test_info(client):
    info = client.get_info()
    assert info.serial == "266608"
    assert info.version == "1.4.2"


def test_instants_are_physically_plausible(client):
    instants = client.get_instants()
    assert 200 < instants.voltage < 250
    assert 0 <= instants.current < 60
    assert instants.power >= 0


def test_clock(client):
    now = client.get_current_time()
    assert now.available
    assert abs((now.moment - dt.datetime.now()).total_seconds()) < 5


def test_event_timestamps(client):
    assert client.get_last_turn_on_time().available
    assert client.get_last_opened_time().available


def test_energy_from_reset(client):
    energy = client.get_energy_from_reset()
    assert energy.t1 >= Decimal("684.92")
    assert energy.t4 == Decimal("0.00")


def test_energy_at_month_start(client):
    energy = client.get_energy_at_month_start(11)
    assert energy.t1 > 0
    with pytest.raises(ValidationError):
        client.get_energy_at_month_start(13)


def test_settings_roundtrip(client):
    assert client.set_power_limit(5500)
    assert client.get_power_limit() == 5500

    assert client.set_energy_limit(1234)
    assert client.get_energy_limit() == 1234

    assert client.set_tariffs_count(3)
    assert client.get_tariffs_count() == 3

    assert client.set_imp_output_options(2)
    assert client.get_imp_output_options() == 2
    assert "кварца" in client.get_imp_output_mode()

    assert client.set_manual_correction_amount(42)
    assert client.get_manual_correction_amount() == 42

    assert client.set_season_switch_flag(True)
    assert client.get_season_switch_flag() is True


def test_display_options_roundtrip(client):
    options = TariffsDisplayOptions(date=True, time=True, t1=True, t2=True)
    assert client.set_tariffs_display_options(options)
    assert client.get_tariffs_display_options() == options


def test_display_intervals_roundtrip(client):
    intervals = DisplayIntervals(5, 6, 7, 8)
    assert client.set_display_intervals(intervals)
    assert client.get_display_intervals() == intervals


def test_limits_validation(client):
    for call, args in (
        (client.set_power_limit, (0,)),
        (client.set_power_limit, (100000,)),
        (client.set_energy_limit, (10000,)),
        (client.set_tariffs_count, (5,)),
        (client.set_manual_correction_amount, (90,)),
        (client.set_imp_output_options, (7,)),
    ):
        with pytest.raises(ValidationError):
            call(*args)


def test_set_time_changes_the_event_log(client):
    moment = dt.datetime(2026, 12, 31, 23, 59, 45)
    assert client.set_current_time(moment)
    assert client.get_last_turn_on_time().moment == moment


def test_holidays(client):
    assert (1, 1) in client.get_holidays()
    assert client.set_holidays([dt.date(2026, 3, 8)])
    assert client.get_holidays()[0] == (8, 3)


def test_snapshot(client):
    snapshot = client.snapshot()
    assert snapshot.instants is not None
    assert snapshot.energy is not None
    payload = snapshot.as_dict()
    assert payload["serial"] == "266608"
    assert float(payload["power"]) >= 0


def test_broken_frame_is_ignored_like_by_a_real_meter():
    meter = VirtualMeter()
    assert meter.handle_request(b"\x00\x00\x00\x00\x00\x00\x00") == b""
    assert meter.handle_request(bytes.fromhex("0004117063 0000".replace(" ", ""))) == b""


def test_virtual_meter_ignores_other_addresses():
    meter = VirtualMeter(net_address=266608)
    request = proto_request(1)
    assert meter.handle_request(request) == b""


def proto_request(address: int) -> bytes:
    from mercury200 import protocol as proto

    return proto.build_request(address, proto.Cmd.GET_TARIFFS_COUNT)
