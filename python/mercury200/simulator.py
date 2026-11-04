"""An in-process Mercury-200 meter.

Useful for tests, demos and for the TV shell when no hardware is attached:
:class:`VirtualMeter` answers exactly like a real device, including drifting
instantaneous values and slowly accumulating energy.
"""

from __future__ import annotations

import datetime as dt
import math
import random
from decimal import Decimal

from . import protocol as proto
from .bcd import from_bcd, to_bcd
from .crc16 import crc_bytes
from .types import DisplayIntervals, TariffsDisplayOptions


class VirtualMeter:
    """A software Mercury-200.02."""

    def __init__(
        self,
        net_address: int = 266608,
        serial: str = "00266608",
        version: tuple[int, int, int] = (1, 4, 2),
        build_date: dt.date = dt.date(2019, 6, 12),
        production_date: dt.date = dt.date(2019, 3, 21),
        tariffs_count: int = 2,
        base_energy: tuple[float, float, float, float] = (684.92, 342.65, 0.0, 0.0),
        seed: int | None = 20240101,
    ) -> None:
        self.net_address = net_address
        self.serial = serial
        self.version = version
        self.build_date = build_date
        self.production_date = production_date
        self.tariffs_count = tariffs_count
        self.battery_voltage = 3.6

        self.season_switch = True
        self.manual_correction = 5
        self.power_limit = 5500  # W
        self.energy_limit = 9999  # kWh
        self.imp_output = 0
        self.display_intervals = DisplayIntervals(10, 10, 5, 5)
        self.display_options = TariffsDisplayOptions(
            date=True, time=True, power=True, total=True, t1=True, t2=True
        )
        self.holidays: list[tuple[int, int]] = [(1, 1), (7, 1), (23, 2), (8, 3), (1, 5), (9, 5)]
        self.last_turned_on = dt.datetime.now() - dt.timedelta(days=6, hours=3)
        self.last_turned_off = dt.datetime.now() - dt.timedelta(days=7, hours=2)
        self.last_opened = dt.datetime.now() - dt.timedelta(days=40)
        self.last_closed = dt.datetime.now() - dt.timedelta(days=40, minutes=-5)

        self._random = random.Random(seed)
        self._energy = [Decimal(str(value)) for value in base_energy]
        self._created = dt.datetime.now()
        self._load = 0.25  # A, smoothed
        self._target_load = 0.25

    # ------------------------------------------------------------------
    # simulated physics
    # ------------------------------------------------------------------
    def active_tariff(self, moment: dt.datetime) -> int:
        """Index of the tariff the meter is counting on right now.

        Two-tariff schedule: 07:00-23:00 -> T1, 23:00-07:00 -> T2.
        """
        if self.tariffs_count < 2:
            return 0
        return 0 if 7 <= moment.hour < 23 else 1

    def _advance(self) -> None:
        """Move the simulated load forward and accumulate energy."""
        now = dt.datetime.now()
        if self._random.random() < 0.08:  # appliances switching on and off
            self._target_load = round(self._random.uniform(0.2, 9.0), 2)
        self._load += (self._target_load - self._load) * 0.25
        self._load = max(0.15, self._load)

    def instants(self) -> tuple[float, float, float]:
        self._advance()
        voltage = 230.0 + 2.0 * math.sin(time_seconds() / 7.0) + self._random.uniform(-0.6, 0.6)
        current = round(self._load + self._random.uniform(-0.03, 0.03), 2)
        power = round(voltage * current * 0.98, 1)
        return round(voltage, 1), current, power

    def energy(self) -> list[Decimal]:
        """Current readings; every call also advances the counter a little."""
        now = dt.datetime.now()
        _, _, power = self.instants()
        increment = Decimal(str(round(power * 0.00005, 4)))
        self._energy[self.active_tariff(now)] += increment
        return list(self._energy)

    # ------------------------------------------------------------------
    # request handling
    # ------------------------------------------------------------------
    def _frame(self, code: int, payload: bytes = b"") -> bytes:
        head = bytes([0x00]) + self.net_address.to_bytes(3, "big") + bytes([code]) + payload
        return head + crc_bytes(head)

    def handle_request(self, request: bytes) -> bytes:
        """Answer one request frame; returns ``b""`` when the CRC is broken."""
        if len(request) < proto.HEADER_LEN + proto.CRC_LEN:
            return b""
        if crc_bytes(request[: -proto.CRC_LEN]) != request[-proto.CRC_LEN :]:
            return b""  # a real meter just stays silent on a corrupted frame
        address = int.from_bytes(request[1:4], "big")
        if address != self.net_address:
            return b""
        code = request[4]
        payload = request[proto.HEADER_LEN : -proto.CRC_LEN]

        handler = self._HANDLERS.get(code)
        if handler is None:
            return b""
        return handler(self, payload)

    # -- read handlers --------------------------------------------------
    def _get_time(self, payload: bytes) -> bytes:
        return self._frame(proto.Cmd.GET_TIME, proto.encode_time(dt.datetime.now()))

    def _get_version(self, payload: bytes) -> bytes:
        version = bytes(self.version)
        build = (
            to_bcd(self.build_date.day)
            + to_bcd(self.build_date.month)
            + to_bcd(self.build_date.year % 100)
        )
        return self._frame(proto.Cmd.GET_VERSION, version + build)

    def _get_serial(self, payload: bytes) -> bytes:
        return self._frame(proto.Cmd.GET_SERIAL, to_bcd(int(self.serial), 8))

    def _get_production_date(self, payload: bytes) -> bytes:
        data = (
            to_bcd(self.production_date.day)
            + to_bcd(self.production_date.month)
            + to_bcd(self.production_date.year % 100)
        )
        return self._frame(proto.Cmd.GET_PRODUCTION_DATE, data)

    def _get_battery(self, payload: bytes) -> bytes:
        whole = int(self.battery_voltage)
        frac = int(round((self.battery_voltage - whole) * 10))
        return self._frame(proto.Cmd.GET_BATTERY_VOLTAGE, to_bcd(whole) + to_bcd(frac))

    def _get_event_time(self, code: int, moment: dt.datetime) -> bytes:
        return self._frame(code, proto.encode_time(moment))

    def _get_last_turn_on(self, payload: bytes) -> bytes:
        return self._get_event_time(proto.Cmd.GET_LAST_TURN_ON, self.last_turned_on)

    def _get_last_turn_off(self, payload: bytes) -> bytes:
        return self._get_event_time(proto.Cmd.GET_LAST_TURN_OFF, self.last_turned_off)

    def _get_last_opened(self, payload: bytes) -> bytes:
        return self._get_event_time(proto.Cmd.GET_LAST_OPENED, self.last_opened)

    def _get_last_closed(self, payload: bytes) -> bytes:
        return self._get_event_time(proto.Cmd.GET_LAST_CLOSED, self.last_closed)

    def _get_season_switch(self, payload: bytes) -> bytes:
        return self._frame(
            proto.Cmd.GET_SEASON_SWITCH, bytes([0xFF if self.season_switch else 0x00])
        )

    def _get_manual_correction(self, payload: bytes) -> bytes:
        return self._frame(proto.Cmd.GET_MANUAL_CORRECTION, bytes([self.manual_correction]))

    def _get_display_intervals(self, payload: bytes) -> bytes:
        intervals = self.display_intervals
        return self._frame(
            proto.Cmd.GET_DISPLAY_INTERVALS,
            bytes(
                [
                    intervals.inactive_energy,
                    intervals.active_energy,
                    intervals.instants,
                    intervals.additional,
                ]
            ),
        )

    def _get_display_options(self, payload: bytes) -> bytes:
        return self._frame(
            proto.Cmd.GET_TARIFFS_DISPLAY, bytes([self.display_options.to_byte()])
        )

    def _get_power_limit(self, payload: bytes) -> bytes:
        # the wire format is tens of watts, the attribute is watts
        return self._frame(
            proto.Cmd.GET_POWER_LIMIT, proto.encode_limit(self.power_limit // 10)
        )

    def _get_energy_limit(self, payload: bytes) -> bytes:
        return self._frame(proto.Cmd.GET_ENERGY_LIMIT, proto.encode_limit(self.energy_limit))

    def _get_imp_output(self, payload: bytes) -> bytes:
        return self._frame(proto.Cmd.GET_IMP_OUTPUT, bytes([self.imp_output]))

    def _get_tariffs_count(self, payload: bytes) -> bytes:
        return self._frame(proto.Cmd.GET_TARIFFS_COUNT, bytes([self.tariffs_count]))

    def _get_energy_from_reset(self, payload: bytes) -> bytes:
        return self._frame(proto.Cmd.GET_ENERGY_FROM_RESET, self._energy_payload())

    def _get_energy_at_month_start(self, payload: bytes) -> bytes:
        month = (payload[0] if payload else 0) + 1
        shifted = list(self.energy())
        # a plausible "month start" snapshot: a bit less than the current total
        factor = Decimal("0.82") + Decimal(month) / Decimal("100")
        return self._frame(
            proto.Cmd.GET_ENERGY_AT_MONTH_START,
            self._energy_payload([value * factor for value in shifted]),
        )

    def _get_holidays(self, payload: bytes) -> bytes:
        page = payload[0] if payload else 0
        chunk = self.holidays[page * 8 : (page + 1) * 8]
        data = bytearray()
        for day, month in chunk:
            data += to_bcd(day) + to_bcd(month)
        data += bytes([0xFF] * (16 - len(data)))
        return self._frame(proto.Cmd.GET_HOLIDAYS, bytes(data))

    def _get_instants(self, payload: bytes) -> bytes:
        voltage, current, power = self.instants()
        voltage_raw = int(round(voltage * 10))
        current_raw = int(round(current * 10))
        power_raw = int(round(power))
        data = (
            to_bcd(voltage_raw, 4) + to_bcd(current_raw, 4) + to_bcd(power_raw, 6)
        )
        return self._frame(proto.Cmd.GET_INSTANTS, data)

    def _energy_payload(self, values: list[Decimal] | None = None) -> bytes:
        values = values if values is not None else self.energy()
        data = bytearray()
        for value in values:
            data += to_bcd(int(value * 100), 8)
        return bytes(data)

    # -- write handlers -------------------------------------------------
    def _ack(self, code: int) -> bytes:
        return self._frame(code)

    def _set_time(self, payload: bytes) -> bytes:
        if len(payload) == 7:
            self.last_turned_on = proto.decode_time(payload).moment or self.last_turned_on
        return self._ack(proto.Cmd.SET_TIME)

    def _set_season_switch(self, payload: bytes) -> bytes:
        self.season_switch = bool(payload[0]) if payload else False
        return self._ack(proto.Cmd.SET_SEASON_SWITCH)

    def _set_manual_correction(self, payload: bytes) -> bytes:
        if payload:
            self.manual_correction = payload[0]
        return self._ack(proto.Cmd.SET_MANUAL_CORRECTION)

    def _set_display_options(self, payload: bytes) -> bytes:
        if payload:
            self.display_options = TariffsDisplayOptions.from_byte(payload[0])
        return self._ack(proto.Cmd.SET_TARIFFS_DISPLAY)

    def _set_display_intervals(self, payload: bytes) -> bytes:
        if len(payload) == 4:
            self.display_intervals = DisplayIntervals(*payload)
        return self._ack(proto.Cmd.SET_DISPLAY_INTERVALS)

    def _set_power_limit(self, payload: bytes) -> bytes:
        if len(payload) == 2:
            self.power_limit = from_bcd(payload) * 10
        return self._ack(proto.Cmd.SET_POWER_LIMIT)

    def _set_energy_limit(self, payload: bytes) -> bytes:
        if len(payload) == 2:
            self.energy_limit = from_bcd(payload)
        return self._ack(proto.Cmd.SET_ENERGY_LIMIT)

    def _set_imp_output(self, payload: bytes) -> bytes:
        if payload:
            self.imp_output = payload[0]
        return self._ack(proto.Cmd.SET_IMP_OUTPUT)

    def _set_tariffs_count(self, payload: bytes) -> bytes:
        if payload:
            self.tariffs_count = payload[0]
        return self._ack(proto.Cmd.SET_TARIFFS_COUNT)

    def _set_holidays(self, payload: bytes) -> bytes:
        pairs = proto.decode_holidays(payload[:16])
        page = payload[16] if len(payload) > 16 else 0
        tail = self.holidays[page * 8 :]
        self.holidays = self.holidays[: page * 8] + pairs + tail[len(pairs) :]
        return self._ack(proto.Cmd.SET_HOLIDAYS)

    _HANDLERS = {
        proto.Cmd.GET_TIME: _get_time,
        proto.Cmd.GET_VERSION: _get_version,
        proto.Cmd.GET_SERIAL: _get_serial,
        proto.Cmd.GET_PRODUCTION_DATE: _get_production_date,
        proto.Cmd.GET_BATTERY_VOLTAGE: _get_battery,
        proto.Cmd.GET_LAST_TURN_ON: _get_last_turn_on,
        proto.Cmd.GET_LAST_TURN_OFF: _get_last_turn_off,
        proto.Cmd.GET_LAST_OPENED: _get_last_opened,
        proto.Cmd.GET_LAST_CLOSED: _get_last_closed,
        proto.Cmd.GET_SEASON_SWITCH: _get_season_switch,
        proto.Cmd.GET_MANUAL_CORRECTION: _get_manual_correction,
        proto.Cmd.GET_DISPLAY_INTERVALS: _get_display_intervals,
        proto.Cmd.GET_TARIFFS_DISPLAY: _get_display_options,
        proto.Cmd.GET_POWER_LIMIT: _get_power_limit,
        proto.Cmd.GET_ENERGY_LIMIT: _get_energy_limit,
        proto.Cmd.GET_IMP_OUTPUT: _get_imp_output,
        proto.Cmd.GET_TARIFFS_COUNT: _get_tariffs_count,
        proto.Cmd.GET_ENERGY_FROM_RESET: _get_energy_from_reset,
        proto.Cmd.GET_ENERGY_AT_MONTH_START: _get_energy_at_month_start,
        proto.Cmd.GET_HOLIDAYS: _get_holidays,
        proto.Cmd.GET_INSTANTS: _get_instants,
        proto.Cmd.SET_TIME: _set_time,
        proto.Cmd.SET_SEASON_SWITCH: _set_season_switch,
        proto.Cmd.SET_MANUAL_CORRECTION: _set_manual_correction,
        proto.Cmd.SET_TARIFFS_DISPLAY: _set_display_options,
        proto.Cmd.SET_DISPLAY_INTERVALS: _set_display_intervals,
        proto.Cmd.SET_POWER_LIMIT: _set_power_limit,
        proto.Cmd.SET_ENERGY_LIMIT: _set_energy_limit,
        proto.Cmd.SET_IMP_OUTPUT: _set_imp_output,
        proto.Cmd.SET_TARIFFS_COUNT: _set_tariffs_count,
        proto.Cmd.SET_HOLIDAYS: _set_holidays,
    }


def time_seconds() -> float:
    return dt.datetime.now().timestamp()
