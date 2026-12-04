# LoRA BS Console

Репозиторий для развёртывания **BS Console** (консоль базовой станции для Vega SH-2 / БС-2.2) и вспомогательного **lora-messenger** на локальном ПК (Windows / Linux).

| Каталог | Назначение |
|---------|------------|
| [`bs-console/`](bs-console/) | Веб-консоль: приём/пересылка кадров через Vega Server, MySQL, тест линии |
| [`lora-messenger/`](lora-messenger/) | Локальный мессенджер и диагностика LoRa (хост/клиент, симуляция) |

## Документация

- **Основное руководство по BS Console:** [`user-manual-bs-console.md`](user-manual-bs-console.md)
- Установка на Windows: [`LOCAL-PC-INSTALL.md`](LOCAL-PC-INSTALL.md)
- Обзор САИ ПС: [`sai-ps-kngm-overview.md`](sai-ps-kngm-overview.md)

## Быстрый старт (Windows)

**Двойной клик по `Start.bat` в корне репозитория** — установит зависимости при первом запуске, откроет браузер на http://127.0.0.1:8090/ и вкладку **«Настройки»** (Vega Server, SQLite по умолчанию, при необходимости MySQL). Порт веб-интерфейса после первого запуска меняется там же, в **«Настройки»** → `web.port` (по умолчанию 8090).

Альтернатива из каталога `bs-console`: `install.bat` и `run.bat`.

### Windows Server

После копии с ноутбука **не переносите** `bs-console\.venv` (в git и официальном zip его нет — `pyvenv.cfg` ссылается на чужой Python). На сервере: Python 3.9+, удалите старый `.venv`, запустите `Start.bat`. Переопределение при создании venv: **`BS_PYTHON`** или локальный `bs-console\configs\python.cmd` (одна ASCII-строка) — см. [`ЗАПУСК.txt`](ЗАПУСК.txt).

Секреты (`configs/console.json`, `launcher.json`, `.env`) в репозиторий не коммитятся — см. `.gitignore`. Каталог `.venv/` в `.gitignore` — не включайте в zip при распространении.