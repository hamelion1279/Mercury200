"""Configuration, app catalog and UI strings of the TV shell."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

CONFIG_DIR = Path(os.environ.get("MERCURY_TV_HOME", Path.home() / ".config" / "mercury-tv"))
CONFIG_FILE = CONFIG_DIR / "config.json"

SHELL_VERSION = "0.3.0"
SHELL_NAME = "Mercury TV Shell"


@dataclass(frozen=True)
class AppEntry:
    """One tile on the home screen."""

    id: str
    title: str
    subtitle: str
    monogram: str
    accent: str
    kind: str = "android"  # internal | android | linux
    target: str = ""  # android package/activity or a linux command
    featured: bool = False

    def with_title(self, title: str) -> "AppEntry":
        return replace(self, title=title)


@dataclass(frozen=True)
class SettingSpec:
    key: str
    label: str
    options: tuple[Any, ...]
    default: Any
    kind: str = "choice"  # choice | number


INTERNAL_APPS: tuple[AppEntry, ...] = (
    AppEntry(
        id="meter",
        title="Электросчётчик",
        subtitle="Меркурий 200.02",
        monogram="СЧ",
        accent="#3ddc97",
        kind="internal",
        target="meter",
        featured=True,
    ),
    AppEntry(
        id="apps",
        title="Все приложения",
        subtitle="Каталог",
        monogram="ПР",
        accent="#5b8cff",
        kind="internal",
        target="apps",
        featured=True,
    ),
    AppEntry(
        id="settings",
        title="Настройки",
        subtitle="Экран, счётчик, плеер",
        monogram="НС",
        accent="#ffb454",
        kind="internal",
        target="settings",
        featured=True,
    ),
    AppEntry(
        id="about",
        title="О телевизоре",
        subtitle="Haier 32 Smart TV S2 Pro",
        monogram="ТВ",
        accent="#c792ea",
        kind="internal",
        target="about",
        featured=True,
    ),
)

#: Real Android packages. Verify them on the TV with
#: ``adb shell pm list packages`` — vendors ship different builds.
CATALOG_APPS: tuple[AppEntry, ...] = (
    AppEntry("youtube", "YouTube", "Android TV", "YT", "#ff4e45",
             "android", "com.google.android.youtube.tv"),
    AppEntry("smarttube", "SmartTube", "YouTube без рекламы", "ST", "#ff6f61",
             "android", "com.liskovsoft.smarttubetv"),
    AppEntry("kodi", "Kodi", "Медиацентр", "KD", "#3ddc97",
             "android", "org.xbmc.kodi"),
    AppEntry("vlc", "VLC", "Плеер", "VL", "#ff8c42",
             "android", "org.videolan.vlc"),
    AppEntry("netflix", "Netflix", "Стриминг", "NF", "#e50914",
             "android", "com.netflix.ninja"),
    AppEntry("kinopoisk", "Кинопоиск", "Онлайн-кинотеатр", "КП", "#f60d3e",
             "android", "ru.kinopoisk"),
    AppEntry("firefox", "Firefox", "Браузер", "FF", "#ff7139",
             "android", "org.mozilla.tv.firefox"),
    AppEntry("files", "Файлы", "USB-накопители", "ФЛ", "#7f8fa6",
             "android", "com.google.android.documentsui"),
    AppEntry("music", "Музыка", "Локальная медиатека", "МЗ", "#a55eea",
             "android", "com.google.android.music"),
    AppEntry("photos", "Фото", "Слайд-шоу", "ФТ", "#26de81",
             "android", "com.google.android.apps.photos"),
)


def default_apps() -> tuple[AppEntry, ...]:
    return INTERNAL_APPS + CATALOG_APPS


SETTINGS: tuple[SettingSpec, ...] = (
    SettingSpec("language", "Язык", ("ru", "en"), "ru"),
    SettingSpec("theme", "Тема", ("dark", "light"), "dark"),
    SettingSpec("clock24", "Формат времени", ("24ч", "12ч"), "24ч"),
    SettingSpec("meter_enabled", "Счётчик", ("вкл", "выкл"), "вкл"),
    SettingSpec("meter_port", "Порт", ("/dev/ttyUSB0", "/dev/ttyS0", "COM5", "демо"), "демо"),
    SettingSpec("meter_address", "Сетевой адрес", ("266608", "1", "2"), "266608"),
    SettingSpec("meter_baud", "Скорость", ("9600", "19200", "38400"), "9600"),
    SettingSpec("poll_interval", "Опрос, с", ("2", "5", "10"), "5"),
    SettingSpec("player", "Плеер", ("mpv", "vlc", "kodi", "авто"), "авто"),
)


STRINGS: dict[str, dict[str, str]] = {
    "ru": {
        "featured": "Рекомендуем",
        "catalog": "Приложения",
        "hint": "↑ ↓ ← →  — навигация        OK — открыть        ⌂ — домой",
        "settings_title": "Настройки",
        "apps_title": "Все приложения",
        "meter_title": "Электросчётчик",
        "about_title": "О телевизоре",
        "player_title": "Запуск приложения",
        "meter_offline": "Нет связи со счётчиком",
        "meter_demo": "Демо-режим (виртуальный счётчик)",
        "voltage": "Напряжение",
        "current": "Ток",
        "power": "Мощность",
        "tariffs": "Накоплено по тарифам",
        "updated": "Обновлено",
        "serial": "Серийный номер",
        "version": "Версия ПО",
        "back": "Назад",
        "launched": "Запуск",
        "not_installed": "Приложение не установлено",
        "greeting_night": "Доброй ночи",
        "greeting_morning": "Доброе утро",
        "greeting_day": "Добрый день",
        "greeting_evening": "Добрый вечер",
        "no_player": "Внешний запуск отключён в этом режиме",
    },
    "en": {
        "featured": "Featured",
        "catalog": "Apps",
        "hint": "↑ ↓ ← →  — navigate        OK — open        ⌂ — home",
        "settings_title": "Settings",
        "apps_title": "All apps",
        "meter_title": "Power meter",
        "about_title": "About TV",
        "player_title": "Launching",
        "meter_offline": "Meter is offline",
        "meter_demo": "Demo mode (virtual meter)",
        "voltage": "Voltage",
        "current": "Current",
        "power": "Power",
        "tariffs": "Energy by tariff",
        "updated": "Updated",
        "serial": "Serial",
        "version": "Firmware",
        "back": "Back",
        "launched": "Launching",
        "not_installed": "App is not installed",
        "greeting_night": "Good night",
        "greeting_morning": "Good morning",
        "greeting_day": "Good afternoon",
        "greeting_evening": "Good evening",
        "no_player": "External launch is disabled in this mode",
    },
}


@dataclass
class Config:
    """Persisted user settings."""

    values: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls) -> "Config":
        values = {spec.key: spec.default for spec in SETTINGS}
        if CONFIG_FILE.exists():
            try:
                stored = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(stored, dict):
                    values.update(stored)
            except (OSError, ValueError):
                pass  # a broken config simply falls back to defaults
        return cls(values)

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(
            json.dumps(self.values, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def get(self, key: str) -> Any:
        return self.values.get(key)

    def set(self, key: str, value: Any) -> None:
        self.values[key] = value

    def cycle(self, key: str, step: int = 1) -> Any:
        """Move a choice setting to the next/previous option and return it."""
        for spec in SETTINGS:
            if spec.key != key:
                continue
            options = list(spec.options)
            current = self.values.get(key, spec.default)
            index = options.index(current) if current in options else 0
            value = options[(index + step) % len(options)]
            self.values[key] = value
            return value
        raise KeyError(key)

    def as_dict(self) -> dict[str, Any]:
        return dict(self.values)


def strings_for(language: str) -> dict[str, str]:
    return STRINGS.get(language, STRINGS["ru"])


__all__ = [
    "AppEntry",
    "SettingSpec",
    "Config",
    "SETTINGS",
    "INTERNAL_APPS",
    "CATALOG_APPS",
    "default_apps",
    "strings_for",
    "SHELL_NAME",
    "SHELL_VERSION",
    "asdict",
]
