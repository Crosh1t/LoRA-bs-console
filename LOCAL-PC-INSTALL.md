# Установка BS Console на локальный ПК (Windows)

## 1. Скачать архив

В проекте Cursor откройте **Context** и скачайте файл:

`media/lora-bs-console-windows.zip`

## 2. Распаковать на диск C:

Распакуйте **содержимое** архива в одну папку, например:

`C:\LoRA\`

Должно получиться **именно так** (две соседние папки — это важно для `run.bat`):

```
C:\LoRA\
  bs-console\
  lora-messenger\
  user-manual-bs-console.md
  sai-ps-kngm-overview.md
```

Полный путь к запуску:

`C:\LoRA\bs-console\run.bat`

## 3. Установка зависимостей

1. Установите [Python 3.9+](https://www.python.org/downloads/) (галочка **Add python.exe to PATH**).
2. По умолчанию база — **SQLite**; MySQL для продакшена — схема `bs-console\schema.sql`.
3. Запуск из корня распаковки: двойной клик **`Start.bat`**, либо `bs-console\install.bat` и `run.bat`.

### Windows Server (копия с ноутбука)

Не копируйте **`bs-console\.venv`** — Python в `pyvenv.cfg` указывает на старый ПК, появится ошибка «Python at specified path was not found». Удалите `.venv` на сервере, установите Python 3.9+, запустите `Start.bat`. Или задайте `BS_PYTHON` (путь к `python.exe` или `py -3`) перед запуском.

## 4. Запуск

```bat
C:\LoRA\Start.bat
```

Параметры Vega — во вкладке **Настройки** в браузере.

Браузер: http://127.0.0.1:8090/

Подробности — в `C:\LoRA\user-manual-bs-console.md`.