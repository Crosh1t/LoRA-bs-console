# Развёртывание BS Console на сервере базовой станции

Пилотная схема: **IOT Vega Server**, **базовая станция БС-2.2** и **BS Console** работают на **одном хосте** (Linux-концентратор или Windows-сервер у объекта). Отдельный «ПК диспетчера» для реле не нужен.

## Топология

```
Считыватель ─ RS-232 ─ SH-2 НСУ (удалённо) ~~~ LoRa ~~~ БС-2.2 ─ Ethernet ─ тот же хост
                                                                    │
                    Vega Server (порт 8002) ◄── ws://127.0.0.1:8002/ ─┤ BS Console (веб :8090)
                                                                    │
Концентратор / ООД ─ RS-232 ─ SH-2 (локально у БС)
```

- **Ethernet** — только связь **БС-2.2 ↔ сеть/Vega** (как в [`user-manual.md`](../user-manual.md)).
- **RS-232** — на стороне **концентратора** (SH-2 локально); НСУ — через эфир LoRa.
- **Данные ПСЧ** на эфире идут **прозрачно**; BS Console **не подключается** к БД Vega и **не требует** MySQL/SQLite для пересылки.

## Конфигурация `configs/console.json`

Минимум для реле на том же сервере, что и Vega:

```json
{
  "server": {
    "type": "vega",
    "url": "ws://127.0.0.1:8002/",
    "login": "bsconsole",
    "password": "…",
    "fport": 2
  },
  "database": {
    "driver": "memory"
  },
  "channel": {
    "name": "Пара SH-2",
    "nsu_dev_eui": "…",
    "conc_dev_eui": "…",
    "enabled": true,
    "psch_code": "01",
    "autosend_target": "conc"
  },
  "web": {
    "host": "127.0.0.1",
    "port": 8090
  }
}
```

| Параметр | Значение |
|----------|----------|
| `server.url` | `ws://127.0.0.1:8002/` — Vega на том же хосте |
| `database.driver` | **`memory`** — журнал только в текущей сессии, файла `data/bs_console.db` нет |
| `channel` | Одна пара SH-2; при старте подставляется в UI и реле; сохранение с вкладки «Консоль» записывает блок обратно в JSON |

Опционально для **долговременного журнала**: `database.driver`: `sqlite` (файл) или `mysql` — см. [`user-manual-bs-console.md`](../user-manual-bs-console.md).

## Установка и запуск

### Linux (типичный концентратор)

```bash
cd bs-console
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp configs/console.example.json configs/console.json
# отредактировать DevEUI и пароль Vega
chmod +x run.sh
./run.sh --no-browser
```

Веб-интерфейс: `http://127.0.0.1:8090/` (с другой машины в сети — проброс порта или смена `web.host`, если политика безопасности объекта это разрешает).

### Windows

Из корня репозитория: **`Start.bat`**, либо в каталоге `bs-console`: `install.bat`, затем `run.bat`.

MySQL **устанавливать не нужно** для режима `memory`.

## Vega Server

- Пользователь `bsconsole` (или свой): `send_data`, `get_devices`, `get_gateways`; онлайн-приём **UPLINK** или **ALL**.
- Оба SH-2 зарегистрированы в классе **C**, прозрачный режим, **FPort 2**.

## Проверка

1. BS Console: статус Vega — «авторизован».
2. Вкладка «Консоль»: DevEUI пары совпадают с Vega AdminTool.
3. Тест линии / трафик с НСУ и концентратора — записи в журнале UI (в `memory` после перезапуска журнал пуст).

## См. также

- [`user-manual-bs-console.md`](../user-manual-bs-console.md)
- [`bs-console/README.md`](../bs-console/README.md)