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

```bat
cd /d C:\LoRA\bs-console
install.bat
copy configs\console.example.json configs\console.json
run.bat
```

Браузер: http://127.0.0.1:8090/

Секреты (`configs/console.json`, `launcher.json`, `.env`) в репозиторий не коммитятся — см. `.gitignore`.