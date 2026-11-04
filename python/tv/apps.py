"""Launching external applications (Android TV or Linux)."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable, Sequence

from .config import AppEntry

LAUNCHER_CATEGORY = "android.intent.category.LAUNCHER"


@dataclass
class CommandResult:
    ok: bool
    message: str
    argv: tuple[str, ...] = ()


def run(argv: Sequence[str], timeout: float = 10.0) -> CommandResult:
    """Run a command and return its outcome as text (never raises)."""
    try:
        proc = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        return CommandResult(False, "команда не найдена: %s" % argv[0], tuple(argv))
    except subprocess.TimeoutExpired:
        return CommandResult(False, "команда не отвечает: %s" % " ".join(argv), tuple(argv))
    except OSError as exc:
        return CommandResult(False, str(exc), tuple(argv))

    output = (proc.stdout or "") + (proc.stderr or "")
    return CommandResult(proc.returncode == 0, output.strip() or "ok", tuple(argv))


class Launcher:
    """Turns a tile into a running application.

    mode:
        ``android`` — ``am start`` / ``monkey`` on the device itself (Termux) or
        through ``adb shell`` when ``adb_target`` is given;
        ``linux``    — plain ``Popen`` (a set-top box / Raspberry Pi);
        ``dry``      — only reports what would be started.
    """

    def __init__(
        self,
        mode: str = "auto",
        adb_target: str | None = None,
        player: str = "авто",
        spawn: Callable[[Sequence[str]], None] | None = None,
    ) -> None:
        if mode == "auto":
            mode = "android" if shutil.which("am") or adb_target else "linux"
        self.mode = mode
        self.adb_target = adb_target
        self.player = player
        self._spawn = spawn or self._default_spawn

    # ------------------------------------------------------------------
    def __call__(self, app: AppEntry) -> tuple[bool, str]:
        if self.mode == "dry":
            return True, "демо: запуск «%s»" % app.title
        if self.mode == "android":
            return self._launch_android(app)
        return self._launch_linux(app)

    # ------------------------------------------------------------------
    def _shell(self, argv: Sequence[str]) -> tuple[str, ...]:
        if self.adb_target:
            return ("adb", "-s", self.adb_target, "shell", *argv)
        return tuple(argv)

    def _launch_android(self, app: AppEntry) -> tuple[bool, str]:
        package = app.target.strip()
        if not package:
            return False, "приложение не задано"

        activity = self._resolve_activity(package)
        if activity:
            result = run(self._shell(("am", "start", "-n", activity)))
            if result.ok:
                return True, "запущено: %s" % app.title
        # monkey works even when the launcher activity is unknown
        result = run(
            self._shell(("monkey", "-p", package, "-c", LAUNCHER_CATEGORY, "1"))
        )
        if result.ok:
            return True, "запущено: %s" % app.title
        return False, "не установлено: %s" % app.title

    def _resolve_activity(self, package: str) -> str | None:
        result = run(
            self._shell(
                ("cmd", "package", "resolve-activity", "--brief", "-c", LAUNCHER_CATEGORY, package)
            )
        )
        if not result.ok:
            return None
        for line in result.message.splitlines():
            line = line.strip()
            if "/" in line and line.startswith(package):
                return line.split()[-1]
        return None

    # ------------------------------------------------------------------
    def _launch_linux(self, app: AppEntry) -> tuple[bool, str]:
        command = self._command_for(app)
        if not command:
            return False, "приложение не найдено: %s" % app.title
        try:
            self._spawn(command)
        except OSError as exc:
            return False, str(exc)
        return True, "запущено: %s" % app.title

    def _command_for(self, app: AppEntry) -> list[str] | None:
        if app.target and ("/" in app.target or " " in app.target):
            return app.target.split()
        binary = shutil.which(app.target or app.id)
        if binary:
            return [binary]
        if self.player != "авто":
            binary = shutil.which(self.player)
            if binary:
                return [binary]
        return None

    @staticmethod
    def _default_spawn(argv: Sequence[str]) -> None:
        subprocess.Popen(
            list(argv),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
