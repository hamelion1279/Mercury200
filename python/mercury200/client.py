"""High level, typed client for the Mercury-200.02 meter."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Iterable, Sequence

from . import protocol as proto
from .errors import ValidationError
from .transport import DEFAULT_BAUDRATE, LoopbackTransport, SerialTransport, Transport
from .types import (
    IMP_OUTPUT_MODES,
    DisplayIntervals,
    Energy,
    Instants,
    MeterInfo,
    MeterTime,
    Snapshot,
    TariffsDisplayOptions,
)

DEFAULT_NET_ADDRESS = 266608


class Mercury200Client:
    """Talks to one meter on the bus.

    >>> client = Mercury200Client.virtual()          # no hardware needed
    >>> client.get_instants().voltage > 200
    True
    """

    def __init__(
        self,
        transport: Transport,
        net_address: int = DEFAULT_NET_ADDRESS,
        timeout: float | None = None,
    ) -> None:
        self.transport = transport
        self.net_address = net_address
        self.timeout = timeout

    # ------------------------------------------------------------------
    # constructors
    # ------------------------------------------------------------------
    @classmethod
    def from_serial(
        cls,
        port: str,
        net_address: int = DEFAULT_NET_ADDRESS,
        baudrate: int = DEFAULT_BAUDRATE,
        timeout: float = 2.0,
        retries: int = 3,
    ) -> "Mercury200Client":
        """Client talking to real hardware on ``port`` (e.g. ``COM5``/``/dev/ttyUSB0``)."""
        return cls(
            SerialTransport(port, baudrate=baudrate, timeout=timeout, retries=retries),
            net_address=net_address,
            timeout=timeout,
        )

    @classmethod
    def virtual(cls, **meter_kwargs: object) -> "Mercury200Client":
        """Client talking to an in-process :class:`~mercury200.simulator.VirtualMeter`."""
        from .simulator import VirtualMeter

        meter = VirtualMeter(**meter_kwargs)  # type: ignore[arg-type]
        return cls(LoopbackTransport(meter), net_address=meter.net_address)

    # ------------------------------------------------------------------
    # plumbing
    # ------------------------------------------------------------------
    def execute(
        self, code: int, payload: bytes = b"", data_len: int | None = None
    ) -> bytes:
        """Send one command and return the validated answer payload."""
        request = proto.build_request(self.net_address, code, payload)
        expected = proto.expected_length(code) if data_len is None else (
            proto.HEADER_LEN + data_len + proto.CRC_LEN
        )
        raw = self.transport.communicate(request, expected, self.timeout)
        return proto.parse_response(raw, self.net_address, code, data_len)

    def close(self) -> None:
        self.transport.close()

    def __enter__(self) -> "Mercury200Client":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # read commands
    # ------------------------------------------------------------------
    def get_version(self) -> str:
        """Firmware version, e.g. ``1.4.2``."""
        return proto.decode_version(self.execute(proto.Cmd.GET_VERSION))[0]

    def get_build_date(self) -> str:
        return proto.decode_version(self.execute(proto.Cmd.GET_VERSION))[1]

    def get_serial(self) -> str:
        return proto.decode_serial(self.execute(proto.Cmd.GET_SERIAL))

    def get_production_date(self) -> str:
        return proto.decode_production_date(self.execute(proto.Cmd.GET_PRODUCTION_DATE))

    def get_battery_voltage(self) -> float:
        return proto.decode_battery_voltage(self.execute(proto.Cmd.GET_BATTERY_VOLTAGE))

    def get_info(self) -> MeterInfo:
        """Version, serial, production date and battery voltage in one go."""
        data = self.execute(proto.Cmd.GET_VERSION)
        version, build_date = proto.decode_version(data)
        return MeterInfo(
            version=version,
            build_date=build_date,
            serial=self.get_serial(),
            production_date=self.get_production_date(),
            battery_voltage=self.get_battery_voltage(),
        )

    def get_current_time(self) -> MeterTime:
        return proto.decode_time(self.execute(proto.Cmd.GET_TIME))

    def get_last_turn_on_time(self) -> MeterTime:
        return proto.decode_time(self.execute(proto.Cmd.GET_LAST_TURN_ON))

    def get_last_turn_off_time(self) -> MeterTime:
        return proto.decode_time(self.execute(proto.Cmd.GET_LAST_TURN_OFF))

    def get_last_opened_time(self) -> MeterTime:
        return proto.decode_time(self.execute(proto.Cmd.GET_LAST_OPENED))

    def get_last_closed_time(self) -> MeterTime:
        return proto.decode_time(self.execute(proto.Cmd.GET_LAST_CLOSED))

    def get_season_switch_flag(self) -> bool:
        return bool(self.execute(proto.Cmd.GET_SEASON_SWITCH)[0])

    def get_manual_correction_amount(self) -> int:
        return self.execute(proto.Cmd.GET_MANUAL_CORRECTION)[0]

    def get_display_intervals(self) -> DisplayIntervals:
        return proto.decode_display_intervals(self.execute(proto.Cmd.GET_DISPLAY_INTERVALS))

    def get_tariffs_display_options(self) -> TariffsDisplayOptions:
        return proto.decode_tariffs_display(self.execute(proto.Cmd.GET_TARIFFS_DISPLAY))

    def get_power_limit(self) -> int:
        """Power limit in watts (the meter stores it in tens of watts)."""
        return proto.decode_limit(self.execute(proto.Cmd.GET_POWER_LIMIT)) * 10

    def get_energy_limit(self) -> int:
        """Energy limit in kWh."""
        return proto.decode_limit(self.execute(proto.Cmd.GET_ENERGY_LIMIT))

    def get_imp_output_options(self) -> int:
        return self.execute(proto.Cmd.GET_IMP_OUTPUT)[0]

    def get_imp_output_mode(self) -> str:
        return IMP_OUTPUT_MODES.get(self.get_imp_output_options(), "неизвестный режим")

    def get_tariffs_count(self) -> int:
        return self.execute(proto.Cmd.GET_TARIFFS_COUNT)[0]

    def get_holidays(self, pages: int = 2) -> list[tuple[int, int]]:
        """Return ``(day, month)`` pairs of the holiday calendar."""
        result: list[tuple[int, int]] = []
        for page in range(pages):
            data = self.execute(proto.Cmd.GET_HOLIDAYS, bytes([page]))
            result.extend(proto.decode_holidays(data))
        return result

    def get_energy_from_reset(self) -> Energy:
        return proto.decode_energy(self.execute(proto.Cmd.GET_ENERGY_FROM_RESET))

    def get_energy_at_month_start(self, month: int) -> Energy:
        if not 1 <= month <= 12:
            raise ValidationError("month must be 1..12, got %r" % month)
        data = self.execute(proto.Cmd.GET_ENERGY_AT_MONTH_START, bytes([month - 1]))
        return proto.decode_energy(data)

    def get_instants(self) -> Instants:
        return proto.decode_instants(self.execute(proto.Cmd.GET_INSTANTS))

    def snapshot(self) -> Snapshot:
        """Poll everything a dashboard needs, tolerating individual failures."""
        def safe(call, *args):
            try:
                return call(*args)
            except Exception:
                return None

        return Snapshot(
            info=safe(self.get_info),
            instants=safe(self.get_instants),
            energy=safe(self.get_energy_from_reset),
            time=safe(self.get_current_time),
            tariffs_count=safe(self.get_tariffs_count),
            power_limit=safe(self.get_power_limit),
            energy_limit=safe(self.get_energy_limit),
        )

    # ------------------------------------------------------------------
    # write commands
    # ------------------------------------------------------------------
    def set_current_time(self, moment: dt.datetime | None = None) -> bool:
        """Set the meter clock (default: the computer's local time)."""
        moment = moment or dt.datetime.now()
        self.execute(proto.Cmd.SET_TIME, proto.encode_time(moment), data_len=0)
        return True

    def set_season_switch_flag(self, enabled: bool) -> bool:
        self.execute(
            proto.Cmd.SET_SEASON_SWITCH,
            bytes([0xFF if enabled else 0x00]),
            data_len=0,
        )
        return True

    def set_manual_correction_amount(self, amount: int) -> bool:
        if not 0 <= amount <= 89:
            raise ValidationError("amount must be 0..89, got %r" % amount)
        self.execute(proto.Cmd.SET_MANUAL_CORRECTION, bytes([amount]), data_len=0)
        return True

    def set_tariffs_display_options(self, options: TariffsDisplayOptions) -> bool:
        self.execute(
            proto.Cmd.SET_TARIFFS_DISPLAY, bytes([options.to_byte()]), data_len=0
        )
        return True

    def set_display_intervals(self, intervals: DisplayIntervals) -> bool:
        for name, value in intervals.__dict__.items():
            if not 0 <= value <= 255:
                raise ValidationError("%s must be 0..255, got %r" % (name, value))
        self.execute(
            proto.Cmd.SET_DISPLAY_INTERVALS,
            bytes(
                [
                    intervals.inactive_energy,
                    intervals.active_energy,
                    intervals.instants,
                    intervals.additional,
                ]
            ),
            data_len=0,
        )
        return True

    def set_power_limit(self, watts: int) -> bool:
        """Set the power limit; the meter resolution is 10 W."""
        if not 0 < watts <= 99990:
            raise ValidationError("power limit must be 1..99990 W, got %r" % watts)
        tens = watts // 10
        self.execute(proto.Cmd.SET_POWER_LIMIT, proto.encode_limit(tens), data_len=0)
        return True

    def set_energy_limit(self, kwh: int) -> bool:
        if not 0 < kwh <= 9999:
            raise ValidationError("energy limit must be 1..9999 kWh, got %r" % kwh)
        self.execute(proto.Cmd.SET_ENERGY_LIMIT, proto.encode_limit(kwh), data_len=0)
        return True

    def set_imp_output_options(self, option: int) -> bool:
        if option not in IMP_OUTPUT_MODES:
            raise ValidationError("impulse output option must be 0..3, got %r" % option)
        self.execute(proto.Cmd.SET_IMP_OUTPUT, bytes([option]), data_len=0)
        return True

    def set_tariffs_count(self, count: int) -> bool:
        if not 1 <= count <= 4:
            raise ValidationError("tariffs count must be 1..4, got %r" % count)
        self.execute(proto.Cmd.SET_TARIFFS_COUNT, bytes([count]), data_len=0)
        return True

    def set_holidays(self, dates: Iterable[dt.date]) -> bool:
        pages = proto.encode_holidays(list(dates))
        for payload in pages:
            self.execute(proto.Cmd.SET_HOLIDAYS, payload, data_len=0)
        return True


def format_energy(values: Sequence[Decimal]) -> list[str]:
    """Render energy values the way the meter display does: ``0684.92``."""
    return ["%07.2f" % value for value in values]
