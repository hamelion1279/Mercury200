# Haier 32 Smart TV S2 Pro — что за железо и что с ним реально можно сделать

## 1. Аппарат

| | |
|---|---|
| Модель | 32 Smart TV S2 Pro, артикул **DH1U6MD04** / **DH1U6MD04RU** |
| Шасси (main board) | **H32S80EFGT** |
| Ревизия платы/прошивки | **DH1U6MD0402** (встречается и **DH1U6MD0401** — это другая прошивка!) |
| Экран | 32", 1920×1080, VA, Direct LED, 60 Гц, HDR10, 250 кд/м², контраст 4000:1 |
| SoC | ARM Cortex quad-core + Mali, **1 ГБ RAM / 16 ГБ ROM** |
| ОС | **Android TV 11** (Google Play, Google Assistant, Chromecast) |
| Тюнер | DVB-T/T2/C/S/S2, CI+ |
| Разъёмы | HDMI 1.4 ×3 (ARC, CEC), USB 2.0 ×2, RJ-45, оптический выход, 3.5 мм, Wi-Fi 802.11ac, BT 5.1 |
| Питание | 60 Вт, 0.5 Вт в режиме ожидания |
| Пульт | U33R; управление со смартфона |
| VESA | 200×100 |

Источники: характеристики [1](https://www.mvideo.ru/products/televizor-haier-32-smart-tv-s2-pro-400377165/specification),
[3](https://haieronline.kz/catalog/electronics/tvs/32-smart-tv-s2-pro/);
ревизии прошивок DH1U6MD0401/DH1U6MD0402 —
[форум televid-sib](http://televid-sib.org/index.php?topic=166911.0);
жалобы владельцев на глючную прошивку и долгий старт — [4PDA](https://4pda.to/forum/index.php?showtopic=1099943&st=40).

## 2. Честные границы: что сделать нельзя

- **Пересобрать заводскую прошивку.** Официальные образы не публикуются в виде исходников; в обращении
  только архивы `.PKG` + `.INI` с ремонтных форумов, загрузчик закрыт, образы подписаны.
  Перепрошивка архивом от **другой ревизии платы** (0401 ↔ 0402) — самый быстрый способ получить кирпич.
- **Поднять DRM/Widevine L1** — привязано к ключам в trustzone; кастомная оболочка на это не влияет.
- **Залить «чистый Android»** — нет ни device tree, ни драйверов панели/тюнера в открытом доступе.

## 3. Что сделать можно (и что делает этот проект)

| Задача | Как | Статус |
|---|---|---|
| Своя оболочка вместо ленты Android TV | Termux + Termux:GUI → `cmd package set-home-activity` | готово, `python -m tv.main --termux` |
| Оболочка на приставке/Raspberry Pi | pygame, полный экран | готово, `python -m tv.main --fullscreen` |
| Снять рекламную шелуху и телеметрию | `pm disable-user --user 0 <package>` через ADB | готово, `tools/haier_adb.py` |
| Ускорить интерфейс | `settings put global window_animation_scale 0.5` и т.п. | готово |
| Показывать показания электросчётчика | Mercury-200 по RS-485 (USB-OTG или TCP-шлюз) | готово |
| Обновить заводскую прошивку | сервисное меню + USB-флешка | **не делаем** — см. п. 2 |

Смена домашнего экрана командой `adb shell cmd package set-home-activity <pkg>/.MainActivity`
поддерживается с Android 8.1 и на Android 10+ работает через RoleManager, то есть на Android TV 11 — да,
работает; штатный ланчер при этом остаётся установленным, откат — одной командой
([примеры](https://github.com/meddouribadis/arclauncher),
[установка прямо из Termux](https://github.com/ageed77/tv-launcher-)).

## 4. Запуск оболочки на самом телевизоре

```bash
# 1) На ТВ: Настройки → О телевизоре → 7 раз нажать «Сборка» → «Вы разработчик»
# 2) Настройки → Система → Для разработчиков: включить «Отладка по USB» и «Сетевая отладка»
# 3) С компьютера:
python -m tools.haier_adb -s 192.168.1.42:5555 bootstrap   # печатает всю последовательность
python -m tools.haier_adb -s 192.168.1.42:5555 info        # убедиться, что это именно DH1U6MD04
```

Дальше на телевизоре в Termux:

```bash
pkg update && pkg install -y python python-pip
pip install pyserial termuxgui
cd mercury200/python
python -m tv.main --termux
```

И сделать оболочку домашним экраном:

```bash
adb shell cmd package set-home-activity com.termux/.app.TermuxActivity
# откат:
python -m tools.haier_adb -s IP:5555 reset-home
```

Управление — пультом: каждая плитка это обычная кнопка Android, фокус движется D-pad'ом, OK открывает.
Отдельно перехватывать коды пульта не нужно, Android сам разруливает фокус.

## 5. Практические ADB-твики для этого ТВ

```bash
# быстрее анимации (на 1 ГБ RAM заметно)
adb shell settings put global window_animation_scale 0.5
adb shell settings put global transition_animation_scale 0.5
adb shell settings put global animator_duration_scale 0.5

# что стоит отключить (проверьте список у себя)
adb shell pm list packages | grep -iE "facebook|crash|analytics|feedback"
adb shell pm disable-user --user 0 <package>     # вернуть: pm enable <package>

# диагностика
adb shell dumpsys meminfo          # не упираемся ли в 1 ГБ
adb shell logcat -d | tail -100
adb shell cmd package resolve-activity -c android.intent.category.HOME -a android.intent.action.MAIN
```

## 6. Подключение счётчика Меркурий-200

RS-485 на Android TV напрямую не завести: USB-OTG с CH340/FTDI на ТВ-боксах обычно остаётся без
драйвера, а `/dev/ttyUSB*` без root недоступен. Рабочие варианты:

1. **TCP-шлюз (рекомендуется):** ESP8266/ESP32 + MAX485, или любой промышленный шлюз RS-485→Ethernet;
   в оболочке указать его адрес — для этого в библиотеку добавлен `TcpTransport`.
2. **USB-OTG + Termux:** `termux-usb -l` должен показать адаптер; если `/dev/bus/usb/...` доступен,
   можно работать через `termux-usb -r`. Зависит от прошивки — проверяется на месте.
3. **Демо-режим:** `python -m tv.main --demo` — встроенный виртуальный счётчик, без железа.

## 7. Риски

- Любые действия с ADB обратимы, кроме `pm uninstall -k --user 0` системных пакетов и прошивки.
- Оболочка **не** заменяет заводскую прошивку: это приложение поверх Android TV.
  Выключили Termux — вернулась штатная оболочка.
- Сервисное меню (Menu + 4-7-2-5, встречается и Menu + 1-1-4-7) и обновление через USB
  (`.PKG`/`.INI` в корне FAT32) описаны для Haier в целом
  ([инструкция](https://www.rbt.ru/doc/info/proshivka-televizora-haier/)); для Android-моделей
  комбинация может не сработать, а неудачная прошивка убивает телевизор. Не делайте это без
  полной копии родного дампа.
