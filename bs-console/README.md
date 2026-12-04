# BS Console

Веб-консоль на **ПК оператора** (WebSocket к **IOT Vega Server** на Linux-концентраторе, **MySQL** на ПК): до **4 пар** SH-2, **двунаправленная** пересылка НСУ↔концентратор, журнал в MySQL, **тест линии** (прямой / обратный / оба), **автоотправка** (интервал от **1 с**, цель conc/nsu/both).

Схема проекта (LoRaWAN без замены протокола САИ ПС на эфире):

```
Считыватель ─ RS-232 ─ SH-2 НСУ ~~~ LoRa ~~~ БС-2.2 ─ Ethernet ─ Vega Server (Linux)
                                              ▲ ws://IP:8002/
                        ПК: BS Console + MySQL (nsu_in→conc_out, conc_in→nsu_out)
                                              ▼ downlink
                        SH-2 конц. ─ RS-232 ─ концентратор / ООД
```

Интеграция с Vega Server переиспользует пакет [`../lora-messenger`](../lora-messenger) (`loramsg.transports`, обёртка SH-2). Мессенджер **не изменяется**.

Документы:

- [Обзор САИ ПС и КНГМ](../sai-ps-kngm-overview.md)
- [Руководство пользователя](../user-manual-bs-console.md)

## Требования

- Python 3.9+
- MySQL 8+ / MariaDB 10.5+ (схема — `schema.sql`)
- IOT Vega Server (типично на Linux-концентраторе, см. [`user-manual.md`](../user-manual.md) §7А)
- Зарегистрированные SH-2 в классе **C**, прозрачный канал, **FPort 2** (как для мессенджера)

## Установка

### Windows

```bat
install.bat
copy configs\console.example.json configs\console.json
```

Отредактируйте `configs\console.json`: `server.url`, учётная запись Vega с `send_data` и онлайн-приёмом UPLINK, параметры MySQL.

```bat
run.bat
```

Откройте http://127.0.0.1:8090/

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
| `channel_pairs` | До 4 пар: DevEUI НСУ/концентратора, код ПСЧ, статус, интервал автоотправки |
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
cd docs/bs-console
export PYTHONPATH="$PWD:$PWD/../lora-messenger"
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