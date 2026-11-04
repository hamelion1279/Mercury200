"""Command line interface for the Mercury-200 meter.

    python -m mercury200 --simulate info
    python -m mercury200 --port /dev/ttyUSB0 --address 266608 instants
    python -m mercury200 --port COM5 energy --month 11 --json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from decimal import Decimal

from .client import Mercury200Client
from .errors import MercuryError
from .types import MeterTime, Snapshot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mercury200", description="Mercury-200.02 electricity meter"
    )
    parser.add_argument("--port", "-p", help="serial port (/dev/ttyUSB0, COM5...)")
    parser.add_argument("--address", "-a", type=int, default=266608, help="network address")
    parser.add_argument("--baud", "-b", type=int, default=9600, help="baud rate")
    parser.add_argument("--timeout", "-t", type=float, default=2.0, help="read timeout, s")
    parser.add_argument("--retries", type=int, default=3, help="attempts per command")
    parser.add_argument(
        "--simulate", action="store_true", help="talk to a virtual meter (demo)"
    )
    parser.add_argument("--json", action="store_true", help="machine readable output")

    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("info", help="version, serial, production date, battery")
    commands.add_parser("instants", help="voltage, current, power")
    commands.add_parser("time", help="meter clock and last power events")
    commands.add_parser("snapshot", help="everything at once")
    commands.add_parser("holidays", help="holiday calendar")
    commands.add_parser("limits", help="power and energy limits")

    energy = commands.add_parser("energy", help="accumulated energy")
    energy.add_argument("--month", type=int, help="readings at the start of month 1..12")

    set_time = commands.add_parser("set-time", help="set the meter clock")
    set_time.add_argument("--to", help="HH:MM:SS or DD.MM.YYYY HH:MM:SS (default: now)")

    power = commands.add_parser("set-power-limit", help="power limit, W (step 10 W)")
    power.add_argument("watts", type=int)

    energy_limit = commands.add_parser("set-energy-limit", help="energy limit, kWh")
    energy_limit.add_argument("kwh", type=int)

    tariffs = commands.add_parser("set-tariffs", help="number of tariffs 1..4")
    tariffs.add_argument("count", type=int)

    season = commands.add_parser("set-season", help="seasonal clock switch")
    season.add_argument("state", choices=("on", "off"))

    return parser


def open_client(args: argparse.Namespace) -> Mercury200Client:
    if args.simulate or not args.port:
        return Mercury200Client.virtual(net_address=args.address)
    return Mercury200Client.from_serial(
        args.port,
        net_address=args.address,
        baudrate=args.baud,
        timeout=args.timeout,
        retries=args.retries,
    )


def _jsonable(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, MeterTime):
        return str(value)
    if isinstance(value, dt.datetime):
        return value.isoformat(timespec="seconds")
    raise TypeError(type(value))


def run(args: argparse.Namespace) -> dict[str, object]:
    client = open_client(args)
    try:
        return _dispatch(client, args)
    finally:
        client.close()


def _dispatch(client: Mercury200Client, args: argparse.Namespace) -> dict[str, object]:
    if args.command == "info":
        info = client.get_info()
        return {
            "Версия ПО": info.version,
            "Дата сборки": info.build_date,
            "Серийный номер": info.serial,
            "Дата выпуска": info.production_date,
            "Напряжение батареи": "%.1f В" % info.battery_voltage,
            "Количество тарифов": client.get_tariffs_count(),
        }

    if args.command == "instants":
        instants = client.get_instants()
        return {
            "Напряжение": "%.1f В" % instants.voltage,
            "Ток": "%.1f А" % instants.current,
            "Мощность": "%.0f Вт" % instants.power,
        }

    if args.command == "time":
        return {
            "Время счётчика": str(client.get_current_time()),
            "Последнее включение": str(client.get_last_turn_on_time()),
            "Последнее выключение": str(client.get_last_turn_off_time()),
            "Последнее вскрытие": str(client.get_last_opened_time()),
            "Последнее закрытие": str(client.get_last_closed_time()),
        }

    if args.command == "energy":
        if args.month:
            energy = client.get_energy_at_month_start(args.month)
            title = "на начало %d месяца" % args.month
        else:
            energy = client.get_energy_from_reset()
            title = "от сброса"
        return {
            "Показания %s" % title: "",
            "T1": "%s кВт·ч" % energy.t1,
            "T2": "%s кВт·ч" % energy.t2,
            "T3": "%s кВт·ч" % energy.t3,
            "T4": "%s кВт·ч" % energy.t4,
            "Сумма": "%s кВт·ч" % energy.total,
        }

    if args.command == "holidays":
        holidays = client.get_holidays()
        return {
            "Праздничные дни": ", ".join("%02d.%02d" % (d, m) for d, m in holidays) or "нет"
        }

    if args.command == "limits":
        return {
            "Лимит мощности": "%d Вт" % client.get_power_limit(),
            "Лимит энергии": "%d кВт·ч" % client.get_energy_limit(),
            "Режим импульсного выхода": client.get_imp_output_mode(),
            "Интервалы отображения": "%s" % (client.get_display_intervals(),),
        }

    if args.command == "snapshot":
        snapshot = client.snapshot()
        data = snapshot.as_dict()
        data["Время счётчика"] = str(snapshot.time)
        return data

    if args.command == "set-time":
        moment = dt.datetime.now()
        if args.to:
            moment = dt.datetime.strptime(args.to, "%d.%m.%Y %H:%M:%S")
        client.set_current_time(moment)
        return {"Установлено время": moment.strftime("%d.%m.%Y %H:%M:%S")}

    if args.command == "set-power-limit":
        client.set_power_limit(args.watts)
        return {"Лимит мощности": "%d Вт" % client.get_power_limit()}

    if args.command == "set-energy-limit":
        client.set_energy_limit(args.kwh)
        return {"Лимит энергии": "%d кВт·ч" % client.get_energy_limit()}

    if args.command == "set-tariffs":
        client.set_tariffs_count(args.count)
        return {"Количество тарифов": client.get_tariffs_count()}

    if args.command == "set-season":
        enabled = args.state == "on"
        client.set_season_switch_flag(enabled)
        return {"Сезонный перевод часов": "включён" if enabled else "выключен"}

    raise SystemExit("unknown command %r" % args.command)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = run(args)
    except MercuryError as exc:
        print("Ошибка: %s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=_jsonable))
    else:
        width = max(len(str(key)) for key in result) if result else 0
        for key, value in result.items():
            print("%-*s  %s" % (width, key, value))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
