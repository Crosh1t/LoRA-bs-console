"""Загрузка и проверка конфигов, понятные сообщения об ошибках порта и сервера."""
from __future__ import annotations

import errno
import json
import os
import re
from typing import List, Tuple

from .protocol import CLIENT_IDS

HEX16 = re.compile(r"^[0-9A-Fa-f]{16}$")
PLACEHOLDER_MARKS = ("ЗАМЕНИТЕ", "CHANGE", "XXXX")
STANDARD_BAUDRATES = (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)


class ConfigError(Exception):
    pass


def load_config(path: str) -> dict:
    if not os.path.exists(path):
        raise ConfigError(
            f"Файл конфигурации не найден: {os.path.abspath(path)}\n"
            f"  Скопируйте пример из папки configs/ и укажите путь в --config.")
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"Ошибка синтаксиса JSON в {path}, строка {exc.lineno}, столбец {exc.colno}: {exc.msg}\n"
            f"  Частые причины: пропущена или лишняя запятая, одинарные кавычки вместо двойных,\n"
            f"  одиночный обратный слэш в пути Windows (пишите C:\\\\путь или C:/путь).") from None
    except UnicodeDecodeError:
        raise ConfigError(f"{path}: файл должен быть в кодировке UTF-8 "
                          f"(в Блокноте: «Сохранить как» → Кодировка UTF-8).") from None


def normalize_eui(value: str) -> str:
    return str(value).replace("-", "").replace(":", "").replace(" ", "").upper()


def _placeholder(value) -> bool:
    return isinstance(value, str) and any(m in value.upper() for m in PLACEHOLDER_MARKS)


def check_host_config(cfg: dict) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warnings: List[str] = []
    srv = cfg.get("server")
    if not isinstance(srv, dict):
        return ["нет раздела \"server\""], warnings
    kind = srv.get("type", "vega")
    if kind == "vega":
        url = str(srv.get("url", ""))
        if not url.startswith(("ws://", "wss://")):
            errors.append(f"server.url должен начинаться с ws:// (например ws://127.0.0.1:8002/), сейчас: {url!r}")
        if not srv.get("login"):
            errors.append("server.login не задан")
        if _placeholder(srv.get("password")) or not srv.get("password"):
            errors.append("server.password не задан — впишите пароль пользователя IOT Vega Server")
        if str(srv.get("login", "")).lower() == "root":
            warnings.append("вход под root работает, но лучше завести отдельного пользователя (раздел 6 чек-листа)")
    elif kind == "chirpstack":
        if not srv.get("application_id") or _placeholder(srv.get("application_id")):
            errors.append("server.application_id не задан")
    else:
        errors.append(f"server.type: неизвестный тип {kind!r} (допустимо vega или chirpstack)")
    clients = cfg.get("clients")
    if not isinstance(clients, list) or not clients:
        errors.append("список \"clients\" пуст — добавьте хотя бы одного абонента")
        return errors, warnings
    ids, euis = set(), set()
    for i, c in enumerate(clients):
        where = f"clients[{i}]"
        try:
            cid = int(c.get("id"))
        except (TypeError, ValueError):
            errors.append(f"{where}.id должен быть числом 1..4")
            continue
        if cid not in CLIENT_IDS:
            errors.append(f"{where}.id = {cid}: допустимо 1..4")
        if cid in ids:
            errors.append(f"{where}.id = {cid} повторяется")
        ids.add(cid)
        eui = normalize_eui(c.get("dev_eui", ""))
        if _placeholder(c.get("dev_eui")):
            errors.append(f"{where}.dev_eui — заглушка из примера: впишите DevEUI модема SH-2 "
                          f"(16 hex-символов с наклейки или из конфигуратора, вкладка «Информация»)")
        elif not HEX16.match(eui):
            errors.append(f"{where}.dev_eui = {c.get('dev_eui')!r}: нужно 16 шестнадцатеричных символов "
                          f"(DevEUI с наклейки SH-2 или из конфигуратора)")
        elif eui.startswith("00000000000000"):
            errors.append(f"{where}.dev_eui = {eui} похоже на заглушку из примера — впишите DevEUI модема")
        if eui in euis:
            errors.append(f"{where}.dev_eui = {eui} повторяется")
        euis.add(eui)
    mtu = int(cfg.get("mtu_down", 48))
    if mtu > 50:
        warnings.append(f"mtu_down = {mtu}: при RX2 DR0–DR2 downlink не больше 51 байта (1 байт занимает тип SH-2)")
    return errors, warnings


def check_client_config(cfg: dict) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warnings: List[str] = []
    try:
        cid = int(cfg.get("id"))
        if cid not in CLIENT_IDS:
            errors.append(f"id = {cid}: допустимо 1..4")
    except (TypeError, ValueError):
        errors.append("id абонента не задан (число 1..4, то же, что у этого ПК в host.json)")
    ser = cfg.get("serial") or {}
    url = str(ser.get("url", ""))
    if not url or _placeholder(url):
        errors.append("serial.url не задан: COM3, /dev/ttyUSB0 или socket://IP:порт")
    baud = ser.get("baudrate", 9600)
    try:
        if int(baud) not in STANDARD_BAUDRATES:
            warnings.append(f"serial.baudrate = {baud}: нестандартная скорость, сверьте с настройкой SH-2")
    except (TypeError, ValueError):
        errors.append(f"serial.baudrate = {baud!r}: нужно число, например 9600")
    if url and not url.startswith(("socket://", "rfc2217://", "loop://")):
        names = [p for p, _d, _h in list_serial_ports()]
        if names and url not in names and url.upper() not in [n.upper() for n in names]:
            warnings.append(f"порт {url} сейчас не найден в системе; есть: {', '.join(names)}")
    return errors, warnings


def report_config(errors: List[str], warnings: List[str], path: str) -> bool:
    for w in warnings:
        print(f"[!] {path}: {w}")
    for e in errors:
        print(f"[X] {path}: {e}")
    if errors:
        print(f"Исправьте {path} и запустите снова. Проверка: python -m loramsg.diag config {path}")
    return not errors


def list_serial_ports() -> List[Tuple[str, str, str]]:
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    return [(p.device, p.description or "", p.hwid or "") for p in sorted(list_ports.comports())]


def explain_serial_error(exc: BaseException, url: str) -> str:
    text = str(exc)
    low = text.lower()
    if url.startswith("socket://"):
        if isinstance(exc, ConnectionRefusedError) or "refused" in low or "10061" in low:
            return (f"{url}: соединение отклонено — SNR-Eth-RS232_C не в режиме TCP Server, "
                    f"другой порт, или к нему уже подключена другая программа")
        if "timed out" in low or "10060" in low or "unreachable" in low:
            return f"{url}: нет ответа — проверьте IP-адрес SNR, кабель Ethernet и подсеть ПК"
        return f"{url}: {text}"
    if "permission denied" in low or "errno 13" in low:
        return (f"нет прав на {url}: в Linux добавьте пользователя в группу dialout "
                f"(sudo usermod -aG dialout $USER, затем перелогиньтесь)")
    if isinstance(exc, PermissionError) or "access is denied" in low or "permissionerror" in low \
            or "отказано в доступе" in low or "resource busy" in low \
            or getattr(exc, "errno", None) in (errno.EACCES, errno.EBUSY):
        return (f"порт {url} занят: закройте PuTTY/Termite, Vega Configurator, второй экземпляр клиента "
                f"или diag, затем порт откроется автоматически")
    if isinstance(exc, FileNotFoundError) or "filenotfounderror" in low or "could not open port" in low \
            or "no such file" in low or "не удается найти" in low:
        names = ", ".join(p for p, _d, _h in list_serial_ports()) or "нет ни одного"
        return (f"порт {url} не найден. Доступные порты: {names}. "
                f"Для USB-COM проверьте драйвер в Диспетчере устройств → «Порты (COM и LPT)»")
    return f"порт {url}: {text}"


def explain_ws_error(exc: BaseException, url: str) -> str:
    name = type(exc).__name__
    text = str(exc)
    if name in ("ClientConnectorError", "ConnectionRefusedError") or "refused" in text.lower():
        return (f"нет соединения с {url}: IOT Vega Server не запущен, неверный IP/порт "
                f"(tcpPort в settings.conf, по умолчанию 8002) или порт закрыт брандмауэром")
    if name == "WSServerHandshakeError":
        return f"{url} ответил, но это не WebSocket API: проверьте порт (tcpPort) и путь (webSocketPath)"
    if name in ("ServerTimeoutError", "TimeoutError"):
        return f"{url}: сервер не отвечает (таймаут)"
    if name == "InvalidURL":
        return f"неверный адрес сервера: {url}"
    return f"{url}: {name}: {text}"


AUTH_ERRORS = {
    "invalid_login_or_password": "неверный логин или пароль (проверьте server.login/password в host.json)",
}


def run_main(app_factory) -> None:
    """Запуск приложения из консоли: понятный текст вместо трассировки.

    app_factory вызывается внутри работающего цикла событий (важно для Python 3.9)."""
    import asyncio
    import sys

    async def _main():
        await app_factory().run()

    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        print("\nОстановлено (Ctrl+C).")
    except ConfigError as exc:
        print(f"\n[X] {exc}")
        sys.exit(2)


def explain_bind_error(exc: OSError, host: str, port: int) -> str:
    if exc.errno in (errno.EADDRINUSE, 10048) or "address already in use" in str(exc).lower():
        return (f"порт веб-интерфейса {port} уже занят — вероятно, программа уже запущена в другом окне. "
                f"Закройте её или задайте другой web.port в конфиге")
    if exc.errno in (errno.EADDRNOTAVAIL, 10049):
        return f"адрес {host} недоступен на этом ПК — укажите web.host = 127.0.0.1"
    return f"не удалось открыть веб-интерфейс {host}:{port}: {exc}"
