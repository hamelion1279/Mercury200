"""Renderer that draws the shell with native Android widgets (Termux:GUI).

This is the backend that runs **on the TV itself**: install Termux and
Termux:GUI from F-Droid/Android APK, then start this module and the home
screen of the shell becomes a real Android Activity.

Remote control works without any key handling: every tile is a focusable
``Button``, so the D-pad moves focus and OK/Enter clicks it — exactly how
Android TV navigation is supposed to work.

Requires the Python bindings::

    pip install termuxgui

The module is import-safe: if ``termuxgui`` is missing it raises a clear
message instead of crashing at import time.
"""

from __future__ import annotations

import sys
import threading
import time

from .core import (
    APPS_SCREEN,
    HOME_SCREEN,
    METER_SCREEN,
    SETTINGS_SCREEN,
    TVShell,
)

try:  # pragma: no cover - depends on the device
    import termuxgui as tg
except ModuleNotFoundError:  # pragma: no cover - depends on the device
    tg = None  # type: ignore[assignment]


MISSING = (
    "Модуль termuxgui не найден. Установите биндинги Termux:GUI:\n"
    "  pip install termuxgui\n"
    "и приложение Termux:GUI на телевизоре."
)


class TermuxRenderer:
    """Renders a :class:`TVShell` as native Android views."""

    def __init__(self, shell: TVShell, refresh: float = 1.0) -> None:
        if tg is None:  # pragma: no cover - depends on the device
            sys.exit(MISSING)
        self.shell = shell
        self.refresh = refresh
        self.connection = tg.Connection()
        self.activity = tg.Activity(self.connection)
        self.buttons: dict[int, object] = {}
        self._stop = threading.Event()
        self._render_generation = -1

    # ------------------------------------------------------------------
    def close(self) -> None:
        self._stop.set()
        try:
            self.connection.close()
        except Exception:
            pass

    # ------------------------------------------------------------------
    def _root(self, vertical: bool = True):
        """Create a fresh root layout; per Termux:GUI this replaces the old one."""
        root = tg.LinearLayout(self.activity)
        root.setvertical(vertical)
        return root

    # ------------------------------------------------------------------
    def render(self) -> None:
        """(Re)build the whole screen from the shell state."""
        shell = self.shell
        self.buttons.clear()

        if shell.screen == HOME_SCREEN:
            self._render_home()
        elif shell.screen == APPS_SCREEN:
            self._render_grid(list(shell.catalog), shell.strings["apps_title"])
        elif shell.screen == SETTINGS_SCREEN:
            self._render_settings()
        elif shell.screen == METER_SCREEN:
            self._render_meter()
        else:
            self._render_message(shell.screen)

        self._render_generation += 1

    # -- screens --------------------------------------------------------
    def _render_home(self) -> None:
        shell = self.shell
        root = self._root()
        tg.TextView(self.activity, shell.greeting, root).settextsize(24)
        tg.TextView(
            self.activity,
            "Haier 32 Smart TV S2 Pro · Android TV 11",
            root,
        )
        for title, apps in shell.rows:
            tg.TextView(self.activity, title, root).settextsize(18)
            row = tg.LinearLayout(self.activity, root)
            row.setvertical(False)
            for app in apps:
                self._tile(row, app, "%s\n%s" % (app.title, app.subtitle))
        self._status(root)

    def _render_grid(self, apps: list[object], title: str) -> None:
        root = self._root()
        tg.TextView(self.activity, title, root).settextsize(24)
        for chunk in range(0, len(apps), 3):
            row = tg.LinearLayout(self.activity, root)
            row.setvertical(False)
            for app in apps[chunk : chunk + 3]:
                self._tile(row, app, app.title)
        back = tg.Button(self.activity, self.shell.strings["back"], root)
        self.buttons[id(back)] = ("BACK", None)

    def _render_settings(self) -> None:
        shell = self.shell
        root = self._root()
        tg.TextView(self.activity, shell.strings["settings_title"], root).settextsize(24)
        for key, label, value in shell.settings_view():
            button = tg.Button(self.activity, "%s: %s  ›" % (label, value), root)
            self.buttons[id(button)] = ("SETTING", key)
        back = tg.Button(self.activity, shell.strings["back"], root)
        self.buttons[id(back)] = ("BACK", None)

    def _render_meter(self) -> None:
        shell = self.shell
        meter = shell.meter
        root = self._root()
        tg.TextView(self.activity, shell.strings["meter_title"], root).settextsize(24)
        if meter.connected:
            text = "%.1f В · %.2f А · %.0f Вт" % (
                meter.voltage or 0,
                meter.current or 0,
                meter.power or 0,
            )
        else:
            text = meter.error or shell.strings["meter_offline"]
        tg.TextView(self.activity, text, root).settextsize(20)
        for name, value in (meter.tariffs or {}).items():
            tg.TextView(self.activity, "%s: %s кВт·ч" % (name, value), root)
        back = tg.Button(self.activity, shell.strings["back"], root)
        self.buttons[id(back)] = ("BACK", None)

    def _render_message(self, screen: str) -> None:
        root = self._root()
        tg.TextView(self.activity, screen, root).settextsize(22)
        back = tg.Button(self.activity, self.shell.strings["back"], root)
        self.buttons[id(back)] = ("BACK", None)

    # -- helpers --------------------------------------------------------
    def _tile(self, parent, app, text: str) -> None:
        button = tg.Button(self.activity, text, parent)
        button.settextsize(18)
        self.buttons[id(button)] = ("APP", app)

    def _status(self, root) -> None:
        meter = self.shell.meter
        if meter.connected:
            text = "⚡ %.0f Вт" % (meter.power or 0)
        else:
            text = self.shell.strings["meter_offline"]
        tg.TextView(self.activity, text, root)

    # ------------------------------------------------------------------
    def loop(self) -> None:
        """Event loop: handle clicks, refresh the meter readings periodically."""
        self.render()
        last = 0.0
        while not self._stop.is_set():
            try:
                event = self.connection.events()
                for ev in event:  # pragma: no cover - needs a device
                    if ev.type == tg.Event.destroy and ev.value.get("finishing"):
                        return
                    if ev.type == tg.Event.click:
                        self._on_click(ev.value.get("id"))
                    elif getattr(tg.Event, "longclick", None) and ev.type == tg.Event.longclick:
                        self._on_click(ev.value.get("id"), back=True)
            except (RuntimeError, OSError):  # pragma: no cover - needs a device
                return

            if time.monotonic() - last > self.refresh:
                last = time.monotonic()
                self.shell.tick()
                if self.shell.screen == METER_SCREEN:
                    self.render()
            time.sleep(0.05)

    def _on_click(self, view_id: int | None, back: bool = False) -> None:
        from .core import OK, BACK

        entry = self.buttons.get(view_id or -1)
        if entry is None:
            return
        kind, payload = entry
        if kind == "APP":
            self.shell.activate(payload)
        elif kind == "SETTING":
            self.shell.config.cycle(payload, -1 if back else 1)
            self.shell.config.save()
        elif kind == "BACK":
            self.shell.handle(BACK)
            self.render()
            return
        else:  # pragma: no cover - defensive
            self.shell.handle(OK)
        self.render()


def run(shell: TVShell, refresh: float = 1.0) -> int:  # pragma: no cover - needs a device
    """Render ``shell`` on the TV until the Activity is destroyed."""
    renderer = TermuxRenderer(shell, refresh=refresh)
    try:
        renderer.loop()
    except KeyboardInterrupt:
        pass
    finally:
        renderer.close()
    return 0
