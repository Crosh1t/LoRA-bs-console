# BS Console

Веб-консоль реле (WebSocket к **IOT Vega Server**): **одна пара** SH-2 (пилот), **двунаправленная** пересылка НСУ↔концентратор, **тест линии**, **автоотправка** (от **1 с**). Опция **`bench_mode`** — UI и тест линии для стенда с двумя ПК-эндпоинтами (`scripts/bench_endpoint.py`). По умолчанию **`database.driver: memory`** (SQLite `:memory:` — без файла на диске; реле **не требует** Vega DB, MySQL или файла SQLite). Опционально `sqlite` / `mysql` для журнала. Блок **`channel`** в `console.json` синхронизируется с UI.

Схема проекта (LoRaWAN без замены протокола САИ ПС на эфире):

```
Считыватель ─ RS-232 ─ SH-2 НСУ ~~~ LoRa ~~~ БС-2.2 ─ Ethernet ─ Vega Server (Linux)
                                              ▲ ws://IP:8002/
                        BS Console (nsu_in→conc_out, conc_in→nsu_out)
                                              ▼ downlink
                        SH-2 конц. ─ RS-232 ─ концентратор / ООД
```

Интеграция с Vega Server использует встроенный `vendor/loramsg` (копия транспорта из lora-messenger); при наличии соседней папки `lora-messenger` она тоже подхватывается.

Документы:

- [Обзор САИ ПС и КНГМ](../sai-ps-kngm-overview.md)
- [Руководство пользователя](../user-manual-bs-console.md)
- [Развёртывание на сервере БС](../docs/DEPLOY-AT-BS-SERVER.md)

## Требования

- Python 3.9+
- Для пилота: только Python; БД **`memory`**. Опционально MySQL 8+ / MariaDB 10.5+ (`schema.sql`) или SQLite-файл — вкладка **Настройки**
- IOT Vega Server (типично на Linux-концентраторе, см. [`user-manual.md`](../user-manual.md) §7А)
- Зарегистрированные SH-2 в классе **C**, прозрачный канал, **FPort 2** (как для мессенджера)

## Установка

### Windows

Из корня репозитория: **двойной клик `Start.bat`**. Или в этом каталоге: `install.bat`, затем `run.bat`.

**Windows Server / копия с другого ПК:** не копируйте каталог `.venv` — в `pyvenv.cfg` указан старый Python. Установите [Python 3.9+](https://www.python.org/downloads/) на сервере, удалите `bs-console\.venv`, запустите `Start.bat` (venv создастся заново). Либо задайте переменную окружения **`BS_PYTHON`** (полный путь к `python.exe` или `py -3`) до запуска. Для фиксированного интерпретатора при создании venv можно положить в `configs\python.cmd` одну ASCII-строку с путём (файл не коммитится в git, только локально).

Параметры Vega и БД — во вкладке **Настройки** (http://127.0.0.1:8090/). `configs/console.json` копируется из примера (**`memory`**, `server.url` = `127.0.0.1:8002`, блок **`channel`**).

### Ошибка `UnicodeEncodeError: latin-1` при запуске (Windows)

Старый `configs/console.json` с `database.driver: mysql` и паролем-заглушкой **«ЗАМЕНИТЕ»** (кириллица) ломает подключение PyMySQL. Исправление:

1. Закройте BS Console.
2. Удалите `configs\console.json`.
3. Запустите снова `Start.bat` или `run.bat` — файл скопируется из `console.example.json` с **SQLite**.
4. Либо оставьте файл: при старте приложение само переключит такой MySQL на SQLite и запишет конфиг.

Для MySQL пароль должен быть только **ASCII/Latin-1**; проверка — при сохранении во вкладке **Настройки**.

### Linux

```bash
cd docs/bs-console
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r ../lora-messenger/requirements.txt
mysql -u root -p < schema.sql
cp configs/console.example.json configs/console.json
# отредактировать configs/console.json
chmod +x run.sh
./run.sh --no-browser
```

Консоль можно запускать **на Windows-ПК в сети сервера** (`server.url` → IP концентратора) или **на самом Linux-концентраторе** (`127.0.0.1:8002`, MySQL локально).

## MySQL

Файл `schema.sql` создаёт БД `bs_console` и таблицы:

| Таблица | Назначение |
|---------|------------|
| `channel_pairs` | Одна пара (`id=1`): DevEUI НСУ/концентратора, код ПСЧ, статус, интервал автоотправки |
| `messages` | Журнал приёма, пересылки и служебных кадров |
| `line_test_runs`, `line_test_hops` | Результаты теста линии по звеньям цепочки |

Терминология полей согласована с [sai-ps-kngm-overview.md](../sai-ps-kngm-overview.md).

## Пользователь Vega Server

Создайте пользователя (AdminTool), например `bsconsole`:

- команды: `send_data`, `get_devices`, `get_gateways`;
- **Онлайн-приём** — включён, направление **UPLINK** или **ALL**.

## Тест линии

Проверяет (насколько возможно без полного железа):

1. WebSocket Vega Server  
2. Наличие uplink через БС (шлюз)  
3. Недавний трафик с обоих SH-2 пары  
4. Downlink тестового кадра на SH-2 концентратора  
5. Uplink ответа по цепочке — **только если** на стороне НСУ есть эхо RS-232 (замыкание или эмулятор ОСА)

⚠ Формат первичных сообщений ПСЧ КНГМ.466452 и служебный кадр `0xBC01` BS Console — **разные уровни**: прикладные данные НСУ идут прозрачно; тестовые кадры помечены в БД `is_test=1`.

## Автоотправка

Для каждой включённой пары задаётся интервал **≥ 1 с** (`autosend_sec` в UI или БД). Планировщик шлёт служебный кадр на SH-2 концентратора.

## Проверка (юнит-тесты)

```bash
cd bs-console
export PYTHONPATH="$PWD/vendor:$PWD"
python3 -m unittest discover -s tests -v
```

## Состав

```
bsconsole/
  app.py            ядро: uplink → MySQL → forward
  db.py             MySQL / SQLite
  line_test.py      этапы теста линии
  service_frame.py  служебные кадры BC01
  autosend.py       таймеры
  vega_bridge.py    импорт loramsg
  webui.py          веб/API
  static/index.html UI
configs/            JSON
schema.sql          MySQL
tests/              юнит-тесты без железа
```