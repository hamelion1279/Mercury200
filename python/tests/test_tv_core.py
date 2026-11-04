"""Behaviour of the TV shell: navigation, launching, settings, meter state."""

import datetime as dt
from decimal import Decimal

import pytest

from tv.config import SETTINGS, Config, default_apps
from tv.core import (
    APPS_SCREEN,
    HOME_SCREEN,
    METER_SCREEN,
    PLAYER_SCREEN,
    SETTINGS_SCREEN,
    MeterState,
    TVShell,
)


def make_shell(launcher=None, clock=None):
    config = Config(values={spec.key: spec.default for spec in SETTINGS})
    clock = clock or (lambda: dt.datetime(2026, 11, 4, 20, 30))
    return TVShell(
        config=config,
        apps=default_apps(),
        clock=clock,
        launcher=launcher or (lambda app: (True, "запущено: %s" % app.title)),
    )


def test_starts_on_home_with_first_tile_focused():
    shell = make_shell()
    assert shell.screen == HOME_SCREEN
    assert shell.row == 0 and shell.col == 0
    assert shell.focused_app().id == "meter"


def test_down_switches_rows_and_clamps():
    shell = make_shell()
    shell.handle("DOWN")
    assert shell.row == 1
    shell.handle("DOWN")
    assert shell.row == 1  # only two rows
    shell.handle("UP")
    assert shell.row == 0


def test_horizontal_navigation_is_clamped():
    shell = make_shell()
    for _ in range(20):
        shell.handle("RIGHT")
    assert shell.col == len(shell.featured) - 1
    for _ in range(20):
        shell.handle("LEFT")
    assert shell.col == 0


def test_ok_on_internal_tile_opens_its_screen():
    shell = make_shell()
    shell.handle("OK")
    assert shell.screen == METER_SCREEN

    shell.handle("HOME")
    shell.handle("RIGHT")
    shell.handle("RIGHT")
    shell.handle("RIGHT")
    shell.handle("OK")
    assert shell.screen == "about"


def test_ok_on_external_tile_calls_the_launcher():
    calls = []
    shell = make_shell(launcher=lambda app: (True, calls.append(app.id) or "ok"))
    shell.handle("DOWN")  # catalog row
    shell.handle("OK")
    assert calls == ["youtube"]
    assert shell.screen == PLAYER_SCREEN
    assert shell.last_launch.ok


def test_failed_launch_is_reported():
    shell = make_shell(launcher=lambda app: (False, "не установлено: %s" % app.title))
    shell.handle("DOWN")
    shell.handle("OK")
    assert not shell.last_launch.ok
    assert shell.toast.startswith("не установлено")


def test_back_and_home_always_land_on_home():
    shell = make_shell()
    shell.screen = APPS_SCREEN
    shell.handle("BACK")
    assert shell.screen == HOME_SCREEN
    shell.screen = METER_SCREEN
    shell.handle("HOME")
    assert shell.screen == HOME_SCREEN


def test_apps_grid_navigation():
    shell = make_shell()
    shell.screen = APPS_SCREEN
    shell.handle("DOWN")
    assert shell.apps_index == 4
    shell.handle("RIGHT")
    assert shell.apps_index == 5
    shell.handle("UP")
    assert shell.apps_index == 1


def test_settings_cycle_and_wrap():
    shell = make_shell()
    shell.screen = SETTINGS_SCREEN
    shell.settings_index = 0  # language
    shell.handle("RIGHT")
    assert shell.config.get("language") == "en"
    assert shell.strings["hint"].startswith("↑")
    shell.handle("LEFT")
    assert shell.config.get("language") == "ru"


def test_settings_navigation_is_clamped():
    shell = make_shell()
    shell.screen = SETTINGS_SCREEN
    for _ in range(50):
        shell.handle("DOWN")
    assert shell.settings_index == len(SETTINGS) - 1
    for _ in range(50):
        shell.handle("UP")
    assert shell.settings_index == 0


def test_toast_expires():
    now = dt.datetime(2026, 11, 4, 20, 0)
    holder = {"now": now}

    def clock():
        return holder["now"]

    shell = make_shell(clock=clock)
    shell.show_toast("привет", seconds=3)
    assert shell.toast == "привет"
    holder["now"] = now + dt.timedelta(seconds=4)
    assert shell.toast is None


def test_greeting_depends_on_time():
    holder = {"now": dt.datetime(2026, 11, 4, 9, 0)}

    def clock():
        return holder["now"]

    shell = make_shell(clock=clock)
    shell.tick()
    assert shell.greeting == "Доброе утро"
    holder["now"] = dt.datetime(2026, 11, 4, 22, 0)
    shell.tick()
    assert shell.greeting == "Добрый вечер"


def test_meter_state_feeds_the_shell():
    shell = make_shell()
    state = MeterState(
        connected=True,
        demo=True,
        voltage=231.4,
        current=1.2,
        power=275.0,
        tariffs={"T1": Decimal("684.92")},
        serial="266608",
        version="1.4.2",
        updated_at=dt.datetime(2026, 11, 4, 20, 30),
    )
    shell.set_meter(state)
    assert shell.meter.status == "demo"
    assert shell.meter.power == 275.0
    assert shell.meter.tariffs["T1"] == Decimal("684.92")


def test_unknown_action_is_ignored():
    shell = make_shell()
    shell.handle("SHAKE")
    assert shell.screen == HOME_SCREEN


def test_about_rows_contain_the_tv_model():
    shell = make_shell()
    rows = dict(shell.about_rows())
    assert "DH1U6MD04RU / H32S80EFGT" in rows.values()
    assert "Android TV 11" in rows.values()
