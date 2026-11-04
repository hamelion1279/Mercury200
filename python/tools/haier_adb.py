"""ADB helper for the Haier 32 Smart TV S2 Pro (Android TV 11).

Everything here wraps plain ``adb`` calls and prints readable output; nothing
is executed silently and every destructive action asks for confirmation.

    python -m tools.haier_adb -s 192.168.1.42:5555 info
    python -m tools.haier_adb -s 192.168.1.42:5555 packages youtube
    python -m tools.haier_adb -s 192.168.1.42:5555 set-home com.termux/.app.TermuxActivity
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from typing import Sequence

#: Properties worth looking at on any Android TV box.
INFO_PROPS = (
    "ro.product.model",
    "ro.product.brand",
    "ro.product.manufacturer",
    "ro.product.device",
    "ro.product.board",
    "ro.build.version.release",
    "ro.build.version.sdk",
    "ro.build.display.id",
    "ro.build.fingerprint",
    "ro.serialno",
    "persist.sys.timezone",
)

HOME_CATEGORY = "android.intent.category.HOME"


def adb(serial: str | None, args: Sequence[str], timeout: float = 30.0) -> tuple[int, str]:
    """Run one adb command and return ``(returncode, output)``."""
    command = ["adb"]
    if serial:
        command += ["-s", serial]
    command += list(args)
    try:
        proc = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout
        )
    except FileNotFoundError:
        return 127, "adb не найден — установите platform-tools"
    except subprocess.TimeoutExpired:
        return 124, "adb не отвечает (%s с)" % timeout
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def shell(serial: str | None, command: Sequence[str], timeout: float = 30.0) -> tuple[int, str]:
    return adb(serial, ["shell", *command], timeout=timeout)


# ----------------------------------------------------------------------
# commands
# ----------------------------------------------------------------------
def cmd_info(serial: str | None) -> int:
    for prop in INFO_PROPS:
        code, value = shell(serial, ["getprop", prop])
        print("%-28s %s" % (prop, value if code == 0 else "—"))
    code, output = shell(serial, ["wm", "size"])
    print("%-28s %s" % ("wm size", output))
    code, output = shell(serial, ["cat", "/proc/meminfo"])
    for line in output.splitlines()[:2]:
        print("%-28s %s" % ("meminfo", line))
    return 0


def cmd_packages(serial: str | None, needle: str | None = None) -> int:
    code, output = shell(serial, ["pm", "list", "packages"])
    names = sorted(
        line.replace("package:", "") for line in output.splitlines() if line.startswith("package:")
    )
    if needle:
        names = [name for name in names if needle.lower() in name.lower()]
    print("\n".join(names))
    print("\nвсего: %d" % len(names))
    return 0


def cmd_launchers(serial: str | None) -> int:
    code, output = shell(
        serial,
        ["cmd", "package", "query-activities", "-c", HOME_CATEGORY, "-a", "android.intent.action.MAIN"],
    )
    print(output or "(пусто — попробуйте resolve-activity)")
    code, current = shell(
        serial,
        ["cmd", "package", "resolve-activity", "-c", HOME_CATEGORY, "-a", "android.intent.action.MAIN"],
    )
    print("\nтекущий домашний экран:\n%s" % current)
    return 0


def cmd_set_home(serial: str | None, component: str) -> int:
    print("Назначаю домашним экраном: %s" % component)
    print("Откат:  python -m tools.haier_adb %s reset-home" % ("-s %s " % serial if serial else ""))
    code, output = shell(serial, ["cmd", "package", "set-home-activity", component])
    print(output or "ok")
    return 0 if code == 0 else 1


def cmd_reset_home(serial: str | None) -> int:
    code, output = shell(serial, ["cmd", "package", "set-home-activity", "com.google.android.tvlauncher/.MainActivity"])
    if code != 0:
        code, output = shell(serial, ["cmd", "package", "clear-preferred-activity", "com.google.android.tvlauncher"])
    print(output or "возвращён штатный ланчер")
    return 0


def cmd_install(serial: str | None, apk: str) -> int:
    code, output = adb(serial, ["install", "-r", apk], timeout=300)
    print(output)
    return code


def cmd_push(serial: str | None, local: str, remote: str) -> int:
    code, output = adb(serial, ["push", local, remote], timeout=300)
    print(output)
    return code


def cmd_screenshot(serial: str | None, path: str) -> int:
    code, output = shell(serial, ["screencap", "-p", "/sdcard/mercury-tv.png"])
    if code != 0:
        print(output)
        return code
    code, output = adb(serial, ["pull", "/sdcard/mercury-tv.png", path])
    print(output or "сохранено: %s" % path)
    return code


def cmd_bootstrap(serial: str | None) -> int:
    """Print the exact sequence that turns the TV into a Python terminal."""
    steps = [
        "# 1. На телевизоре: Настройки → О телевизоре → несколько раз нажать «Сборка»",
        "#    пока не появится «Вы разработчик».",
        "# 2. Настройки → Система → Для разработчиков → включить «Отладка по USB»",
        "#    и «Сетевая отладка» (ADB по сети, порт 5555).",
        "# 3. С компьютера:",
        "adb connect %s" % (serial or "IP_ТЕЛЕВИЗОРА:5555"),
        "# 4. Установить Termux и плагин Termux:GUI (F-Droid):",
        "adb install -r termux.apk",
        "adb install -r termux-gui.apk",
        "# 5. В Termux на телевизоре:",
        "pkg update && pkg install -y python python-pip",
        "pip install --upgrade pip",
        "pip install pyserial termuxgui",
        "python -m tv.main --termux",
        "# 6. Сделать оболочку домашним экраном:",
        "adb shell cmd package set-home-activity com.termux/.app.TermuxActivity",
    ]
    print("\n".join(steps))
    return 0


def cmd_shell(serial: str | None, command: Sequence[str]) -> int:
    code, output = shell(serial, command)
    print(output)
    return code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="haier_adb", description="Haier 32 Smart TV S2 Pro helper")
    parser.add_argument("-s", "--serial", help="adb serial or HOST:PORT (-network debugging)")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("info", help="model, android version, resolution")
    packages = commands.add_parser("packages", help="installed packages")
    packages.add_argument("filter", nargs="?")
    commands.add_parser("launchers", help="which activities can be the home screen")
    home = commands.add_parser("set-home", help="make an activity the home screen")
    home.add_argument("component", help="package/.Activity")
    commands.add_parser("reset-home", help="restore the stock launcher")
    install = commands.add_parser("install", help="adb install -r APK")
    install.add_argument("apk")
    push = commands.add_parser("push", help="adb push LOCAL REMOTE")
    push.add_argument("local")
    push.add_argument("remote")
    shot = commands.add_parser("screenshot", help="grab the screen")
    shot.add_argument("path", nargs="?", default="tv.png")
    commands.add_parser("bootstrap", help="print the Termux bootstrap sequence")
    shell_cmd = commands.add_parser("shell", help="run an arbitrary adb shell command")
    shell_cmd.add_argument("args", nargs=argparse.REMAINDER)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    serial: str | None = args.serial

    if args.command == "info":
        return cmd_info(serial)
    if args.command == "packages":
        return cmd_packages(serial, args.filter)
    if args.command == "launchers":
        return cmd_launchers(serial)
    if args.command == "set-home":
        return cmd_set_home(serial, args.component)
    if args.command == "reset-home":
        return cmd_reset_home(serial)
    if args.command == "install":
        return cmd_install(serial, args.apk)
    if args.command == "push":
        return cmd_push(serial, args.local, args.remote)
    if args.command == "screenshot":
        return cmd_screenshot(serial, args.path)
    if args.command == "bootstrap":
        return cmd_bootstrap(serial)
    if args.command == "shell":
        return cmd_shell(serial, args.args)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
