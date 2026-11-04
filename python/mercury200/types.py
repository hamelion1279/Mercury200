"""Typed results returned by the Mercury-200 commands."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Final

WEEKDAYS_RU: Final[tuple[str, ...]] = (
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
)

WEEKDAYS_EN: Final[tuple[str, ...]] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

IMP_OUTPUT_MODES: Final[dict[int, str]] = {
    0: "5000 имп/кВт·ч",
    1: "10000 имп/кВт·ч",
    2: "частота кварца",
    3: "управление нагрузкой",
}


@dataclass(frozen=True)
class Energy:
    """Accumulated energy per tariff, kWh."""

    t1: Decimal
    t2: Decimal
    t3: Decimal
    t4: Decimal

    @property
    def total(self) -> Decimal:
        return self.t1 + self.t2 + self.t3 + self.t4

    def as_dict(self) -> dict[str, Decimal]:
        return {"T1": self.t1, "T2": self.t2, "T3": self.t3, "T4": self.t4}


@dataclass(frozen=True)
class Instants:
    """Instantaneous measurements: voltage (V), current (A), active power (W)."""

    voltage: float
    current: float
    power: float


@dataclass(frozen=True)
class DisplayIntervals:
    """How long (seconds) each group of values stays on the display."""

    inactive_energy: int
    active_energy: int
    instants: int
    additional: int


@dataclass(frozen=True)
class TariffsDisplayOptions:
    """Which values are shown on the meter display."""

    date: bool = False
    time: bool = False
    power: bool = False
    total: bool = False
    t4: bool = False
    t3: bool = False
    t2: bool = False
    t1: bool = False

    @classmethod
    def from_byte(cls, value: int) -> "TariffsDisplayOptions":
        return cls(
            date=bool(value & 0x80),
            time=bool(value & 0x40),
            power=bool(value & 0x20),
            total=bool(value & 0x10),
            t4=bool(value & 0x08),
            t3=bool(value & 0x04),
            t2=bool(value & 0x02),
            t1=bool(value & 0x01),
        )

    def to_byte(self) -> int:
        return (
            (0x80 if self.date else 0)
            | (0x40 if self.time else 0)
            | (0x20 if self.power else 0)
            | (0x10 if self.total else 0)
            | (0x08 if self.t4 else 0)
            | (0x04 if self.t3 else 0)
            | (0x02 if self.t2 else 0)
            | (0x01 if self.t1 else 0)
        )


@dataclass(frozen=True)
class MeterTime:
    """A timestamp kept by the meter.

    ``weekday`` is 1..7 (Monday..Sunday). The meter stores 0 or a value > 7
    when the event has never happened, which is exposed as ``available``.
    """

    moment: dt.datetime | None = None
    weekday: int | None = None

    @property
    def available(self) -> bool:
        return self.moment is not None

    def __str__(self) -> str:
        if self.moment is None:
            return "--:--"
        stamp = self.moment.strftime("%d.%m.%Y %H:%M:%S")
        if self.weekday:
            return "%s, %s" % (stamp, WEEKDAYS_RU[self.weekday - 1])
        return stamp


@dataclass(frozen=True)
class MeterInfo:
    """Everything the meter reports about itself."""

    version: str
    build_date: str
    serial: str
    production_date: str
    battery_voltage: float


@dataclass(frozen=True)
class Snapshot:
    """A single poll of the meter, ready to be rendered or published."""

    info: MeterInfo | None = None
    instants: Instants | None = None
    energy: Energy | None = None
    time: MeterTime | None = None
    tariffs_count: int | None = None
    power_limit: int | None = None
    energy_limit: int | None = None
    taken_at: dt.datetime = field(default_factory=dt.datetime.now)

    def as_dict(self) -> dict[str, object]:
        return {
            "voltage": self.instants.voltage if self.instants else None,
            "current": self.instants.current if self.instants else None,
            "power": self.instants.power if self.instants else None,
            "energy": {k: str(v) for k, v in self.energy.as_dict().items()}
            if self.energy
            else None,
            "serial": self.info.serial if self.info else None,
            "version": self.info.version if self.info else None,
            "taken_at": self.taken_at.isoformat(timespec="seconds"),
        }
