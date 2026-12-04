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
2. Установите **MySQL** или MariaDB, создайте базу командой из `C:\LoRA\bs-console\schema.sql`.
3. Откройте командную строку:

```bat
cd /d C:\LoRA\bs-console
install.bat
copy configs\console.example.json configs\console.json
```

4. Отредактируйте `C:\LoRA\bs-console\configs\console.json` (адрес Vega Server, MySQL, DevEUI пар).

## 4. Запуск

```bat
cd /d C:\LoRA\bs-console
run.bat
```

Браузер: http://127.0.0.1:8090/

Подробности — в `C:\LoRA\user-manual-bs-console.md`.