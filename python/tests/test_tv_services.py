"""Launcher and meter polling."""

import datetime as dt

from mercury200 import Mercury200Client

from tv.apps import Launcher
from tv.config import AppEntry, Config, SETTINGS
from tv.core import TVShell, MeterState
from tv.meter import MeterService, client_from_config


def test_dry_launcher_never_touches_the_system():
    launcher = Launcher(mode="dry")
    ok, message = launcher(AppEntry("x", "X", "", "X", "#fff", "android", "com.example.x"))
    assert ok and "демо" in message


def test_linux_launcher_spawns_the_program():
    spawned = []
    launcher = Launcher(mode="linux", spawn=spawned.append)
    app = AppEntry("kodi", "Kodi", "", "KD", "#fff", "linux", "/usr/bin/kodi --fullscreen")
    ok, message = launcher(app)
    assert ok
    assert spawned == [["/usr/bin/kodi", "--fullscreen"]]


def test_linux_launcher_reports_a_missing_program():
    launcher = Launcher(mode="linux")
    ok, message = launcher(AppEntry("nope", "Nope", "", "NP", "#fff", "linux", "definitely-not-installed"))
    assert not ok and "не найдено" in message


def test_client_from_config_falls_back_to_the_virtual_meter():
    config = Config(values={spec.key: spec.default for spec in SETTINGS})
    assert isinstance(client_from_config(config), Mercury200Client)

    config.set("meter_port", "/dev/definitely-not-there")
    client = client_from_config(config)
    assert type(client.transport).__name__ == "SerialTransport"


def test_meter_service_fills_the_shell_state():
    shell = TVShell(config=Config(values={s.key: s.default for s in SETTINGS}))
    service = MeterService(shell, interval=0.1)
    state = service.poll_once()

    assert isinstance(state, MeterState)
    assert state.connected
    assert state.demo  # LoopbackTransport -> virtual meter
    assert state.voltage and 200 < state.voltage < 250
    assert shell.meter.status == "demo"
    assert list(shell.meter.tariffs)[:2] == ["T1", "T2"]


def test_meter_service_survives_a_dead_meter():
    class Dead:
        def snapshot(self):
            raise RuntimeError("порт недоступен")

    class DeadClient:
        transport = None

        def snapshot(self):
            raise RuntimeError("порт недоступен")

        def close(self):
            pass

    shell = TVShell(config=Config(values={s.key: s.default for s in SETTINGS}))
    service = MeterService(shell, client_factory=DeadClient, interval=0.1)
    try:
        service.poll_once()
    except Exception as exc:  # the UI must never die because of the meter
        raise AssertionError("poll_once should swallow errors, got %r" % exc)
