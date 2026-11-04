# Mercury200 на Python + Mercury TV Shell

Две части в одном пакете:

1. **`mercury200/`** — протокол электросчётчика Меркурий 200.02: типизированный клиент,
   транспорт с ретраями, виртуальный счётчик для тестов, CLI.
2. **`tv/`** — оболочка для телевизора на Python: домашний экран, плитки приложений,
   настройки, экран счётчика. Работает и на приставке (pygame), и **на самом Android TV**
   (Termux + Termux:GUI), и в браузере (headless-превью).

```bash
python -m venv .venv && . .venv/bin/pip install -q -r requirements.txt
```

## Библиотека счётчика

```python
from mercury200 import Mercury200Client

client = Mercury200Client.from_serial("/dev/ttyUSB0", net_address=266608)
print(client.get_energy_from_reset().t1)   # 684.92
print(client.get_instants())               # Instants(voltage=231.4, current=1.2, power=274.0)
client.set_power_limit(5500)               # Вт, шаг 10 Вт

# без железа — виртуальный счётчик, отвечает как настоящий
demo = Mercury200Client.virtual()
demo.snapshot().as_dict()

# шлюз RS-485 -> Ethernet/Wi-Fi
from mercury200.transport import TcpTransport
remote = Mercury200Client(TcpTransport("192.168.1.50", port=23), net_address=266608)
```

### CLI

```bash
python -m mercury200 --simulate info
python -m mercury200 -p /dev/ttyUSB0 -a 266608 instants
python -m mercury200 -p COM5 energy --month 11 --json
python -m mercury200 -p /dev/ttyUSB0 set-power-limit 5500
python -m mercury200 -p /dev/ttyUSB0 set-time --to "04.11.2026 21:37:05"
```

### Что исправлено по сравнению с Go-версией

| Проблема в Go-коде | Как стало |
|---|---|
| `strconv.ParseInt(strconv.Itoa(13), 16, 64)` → 13 часов уходят как **19** (десятичное число парсится как hex) | честный BCD: `to_bcd`/`from_bcd`, в тестах заколочен именно этот случай |
| `log.Fatal` внутри библиотеки убивает хост-процесс | типизированные исключения (`MeterTimeout`, `CRCError`, `UnexpectedResponse`, `ValidationError`) |
| одно чтение `s.Read` — ответ часто приходит не целиком | `read_exactly` с дедлайном + ретраи, порт держим открытым |
| `CheckCrc(buf, respLen)` режет по ожидаемой длине → паника на коротком ответе | проверка по факту: адрес, код команды, длина, CRC |
| ошибки не возвращаются (`""`, `-1`) | ошибки возвращаются, есть `snapshot()` для частичных сбоев |
| строки вместо чисел (`Energy.T1 string`) | `Decimal` для энергии, `float` для мгновенных значений, dataclass'ы |
| нет `go.mod`, импорты в стиле GOPATH | обычный пакет с `pyproject.toml` |
| нет тестов | 56 тестов, включая сквозной прогон всех 32 команд на виртуальном счётчике |

## Оболочка для телевизора

```bash
python -m tv.main --fullscreen            # приставка / Raspberry Pi
python -m tv.main --termux                # прямо на Android TV через Termux:GUI
python -m tv.main --headless --web 8000   # превью в браузере, стрелки = пульт
python -m tv.main --demo --shots docs/screens
```

Структура:

| Файл | Зачем |
|---|---|
| `tv/core.py` | чистая логика: экраны, фокус, навигация, настройки (без pygame и Android) |
| `tv/render_pygame.py` | отрисовка 1920×1080, масштабируется под любой экран |
| `tv/render_termux.py` | те же экраны на нативных виджетах Android через Termux:GUI |
| `tv/meter.py` | фоновый опрос счётчика, не роняет UI при обрыве связи |
| `tv/apps.py` | запуск приложений: `am start`/`monkey` на Android, `Popen` на Linux |
| `tv/webpreview.py` | MJPEG-поток + `/key/UP` — браузер как пульт |
| `tools/haier_adb.py` | ADB-помощник для Haier: info, packages, set-home, screenshot, bootstrap |

Управление: `↑ ↓ ← →`, `Enter` — открыть, `Esc` — назад, `H` — домой, `Q` — выход.

Про целевой телевизор (Haier 32 Smart TV S2 Pro, Android TV 11, плата DH1U6MD0402) —
см. [docs/haier-32smart-tv-s2-pro.md](docs/haier-32smart-tv-s2-pro.md): что на нём реально
сделать, а что нет (спойлер: заводскую прошивку переписать нельзя, оболочку — можно).

## Тесты

```bash
.venv/bin/python -m pytest tests -q
```
