"""Pure logic of the TV shell: screens, focus, navigation, settings.

This module deliberately knows nothing about pygame, Android or serial ports —
everything is plain data, so the whole remote-control behaviour can be unit
tested without a screen.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Callable, Iterable, Sequence

from .config import (
    SETTINGS,
    SHELL_NAME,
    SHELL_VERSION,
    AppEntry,
    Config,
    default_apps,
    strings_for,
)

UP, DOWN, LEFT, RIGHT, OK, BACK, HOME = "UP", "DOWN", "LEFT", "RIGHT", "OK", "BACK", "HOME"
ACTIONS: tuple[str, ...] = (UP, DOWN, LEFT, RIGHT, OK, BACK, HOME)

HOME_SCREEN, APPS_SCREEN, SETTINGS_SCREEN, METER_SCREEN, PLAYER_SCREEN, ABOUT_SCREEN = (
    "home",
    "apps",
    "settings",
    "meter",
    "player",
    "about",
)

APPS_COLUMNS = 4


@dataclass
class MeterState:
    """Last known reading of the meter."""

    connected: bool = False
    demo: bool = False
    error: str | None = None
    voltage: float | None = None
    current: float | None = None
    power: float | None = None
    tariffs: dict[str, Decimal] = field(default_factory=dict)
    serial: str | None = None
    version: str | None = None
    updated_at: dt.datetime | None = None
    polls: int = 0

    @property
    def status(self) -> str:
        if self.connected:
            return "demo" if self.demo else "online"
        return "offline"


@dataclass
class LaunchResult:
    app: AppEntry
    ok: bool
    message: str
    at: dt.datetime = field(default_factory=dt.datetime.now)


class TVShell:
    """The state machine behind the remote control."""

    def __init__(
        self,
        config: Config | None = None,
        apps: Iterable[AppEntry] | None = None,
        clock: Callable[[], dt.datetime] = dt.datetime.now,
        launcher: Callable[[AppEntry], tuple[bool, str]] | None = None,
        system_info: dict[str, str] | None = None,
    ) -> None:
        self.config = config or Config.load()
        self.apps: tuple[AppEntry, ...] = tuple(apps) if apps else default_apps()
        self.clock = clock
        self._launcher = launcher
        self.system_info = system_info or {}

        self.screen = HOME_SCREEN
        self.row = 0
        self.col = 0
        self.apps_index = 0
        self.settings_index = 0
        self.meter = MeterState()
        self.last_launch: LaunchResult | None = None
        self._toast: tuple[str, dt.datetime] | None = None
        self.now = self.clock()
        self.powered_on_at = self.now

    # ------------------------------------------------------------------
    # derived data
    # ------------------------------------------------------------------
    @property
    def language(self) -> str:
        return str(self.config.get("language") or "ru")

    @property
    def strings(self) -> dict[str, str]:
        return strings_for(self.language)

    @property
    def featured(self) -> tuple[AppEntry, ...]:
        return tuple(app for app in self.apps if app.featured)

    @property
    def catalog(self) -> tuple[AppEntry, ...]:
        return tuple(app for app in self.apps if not app.featured)

    @property
    def rows(self) -> tuple[tuple[str, tuple[AppEntry, ...]], ...]:
        strings = self.strings
        return ((strings["featured"], self.featured), (strings["catalog"], self.catalog))

    @property
    def toast(self) -> str | None:
        if self._toast is None:
            return None
        text, expires = self._toast
        return text if self.clock() < expires else None

    @property
    def greeting(self) -> str:
        strings = self.strings
        hour = self.now.hour
        if hour < 6:
            return strings["greeting_night"]
        if hour < 12:
            return strings["greeting_morning"]
        if hour < 18:
            return strings["greeting_day"]
        return strings["greeting_evening"]

    @property
    def uptime(self) -> dt.timedelta:
        return self.now - self.powered_on_at

    def focused_app(self) -> AppEntry | None:
        if self.screen == HOME_SCREEN:
            row = self.rows[self.row][1]
            if not row:
                return None
            return row[min(self.col, len(row) - 1)]
        if self.screen == APPS_SCREEN:
            catalog = self.catalog
            return catalog[min(self.apps_index, len(catalog) - 1)] if catalog else None
        return None

    def settings_view(self) -> list[tuple[str, str, object]]:
        return [
            (spec.key, spec.label, self.config.get(spec.key)) for spec in SETTINGS
        ]

    # ------------------------------------------------------------------
    # input
    # ------------------------------------------------------------------
    def handle(self, action: str) -> None:
        action = action.upper()
        if action not in ACTIONS:
            return
        if action == HOME:
            self.screen = HOME_SCREEN
            return
        if action == BACK:
            self.screen = HOME_SCREEN
            return

        handler = getattr(self, "_on_%s_%s" % (self.screen, action.lower()), None)
        if handler is not None:
            handler()

    # -- home -----------------------------------------------------------
    def _on_home_up(self) -> None:
        self.row = max(0, self.row - 1)
        self._clamp_col()

    def _on_home_down(self) -> None:
        self.row = min(len(self.rows) - 1, self.row + 1)
        self._clamp_col()

    def _on_home_left(self) -> None:
        self.col = max(0, self.col - 1)

    def _on_home_right(self) -> None:
        self.col = min(len(self.rows[self.row][1]) - 1, self.col + 1)

    def _on_home_ok(self) -> None:
        app = self.focused_app()
        if app is not None:
            self.activate(app)

    def _clamp_col(self) -> None:
        self.col = min(self.col, max(0, len(self.rows[self.row][1]) - 1))

    # -- apps -----------------------------------------------------------
    def _on_apps_up(self) -> None:
        self.apps_index = max(0, self.apps_index - APPS_COLUMNS)

    def _on_apps_down(self) -> None:
        self.apps_index = min(len(self.catalog) - 1, self.apps_index + APPS_COLUMNS)

    def _on_apps_left(self) -> None:
        self.apps_index = max(0, self.apps_index - 1)

    def _on_apps_right(self) -> None:
        self.apps_index = min(len(self.catalog) - 1, self.apps_index + 1)

    def _on_apps_ok(self) -> None:
        app = self.focused_app()
        if app is not None:
            self.activate(app)

    # -- settings -------------------------------------------------------
    def _on_settings_up(self) -> None:
        self.settings_index = max(0, self.settings_index - 1)

    def _on_settings_down(self) -> None:
        self.settings_index = min(len(SETTINGS) - 1, self.settings_index + 1)

    def _on_settings_left(self) -> None:
        self._cycle_setting(-1)

    def _on_settings_right(self) -> None:
        self._cycle_setting(1)

    def _on_settings_ok(self) -> None:
        self._cycle_setting(1)

    def _cycle_setting(self, step: int) -> None:
        spec = SETTINGS[min(self.settings_index, len(SETTINGS) - 1)]
        self.config.cycle(spec.key, step)
        if spec.key == "language":
            self.apps = self._retitle(self.apps)

    @staticmethod
    def _retitle(apps: Sequence[AppEntry]) -> tuple[AppEntry, ...]:
        return tuple(apps)

    # -- simple screens --------------------------------------------------
    def _on_meter_back(self) -> None:
        self.screen = HOME_SCREEN

    _on_player_ok = _on_meter_back
    _on_player_back = _on_meter_back
    _on_about_ok = _on_meter_back
    _on_about_back = _on_meter_back

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def activate(self, app: AppEntry) -> LaunchResult:
        """Open a tile: internal screens navigate, external apps get launched."""
        if app.kind == "internal":
            self.screen = app.target or HOME_SCREEN
            result = LaunchResult(app, True, app.title)
        elif self._launcher is None:
            self.screen = PLAYER_SCREEN
            result = LaunchResult(app, False, self.strings["no_player"])
            self.show_toast(result.message)
        else:
            ok, message = self._launcher(app)
            self.screen = PLAYER_SCREEN
            result = LaunchResult(app, ok, message)
            self.show_toast(message)

        self.last_launch = result
        return result

    def show_toast(self, text: str, seconds: float = 3.0) -> None:
        self._toast = (text, self.clock() + dt.timedelta(seconds=seconds))

    def set_meter(self, state: MeterState) -> None:
        self.meter = state

    def tick(self) -> None:
        """Advance the clock; called once per rendered frame."""
        self.now = self.clock()

    # ------------------------------------------------------------------
    # rendering helpers
    # ------------------------------------------------------------------
    def about_rows(self) -> list[tuple[str, str]]:
        import platform
        import sys

        rows = [
            ("Оболочка", "%s %s" % (SHELL_NAME, SHELL_VERSION)),
            ("Телевизор", "Haier 32 Smart TV S2 Pro"),
            ("Модель", "DH1U6MD04RU / H32S80EFGT"),
            ("Плата", "DH1U6MD0402"),
            ("Платформа", "Android TV 11"),
        ]
        rows.extend(sorted(self.system_info.items()))
        rows.append(("Python", sys.version.split()[0]))
        rows.append(("Платформа Python", platform.platform()))
        return rows
