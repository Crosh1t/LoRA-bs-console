"""Диагностика оборудования и настроек без запуска мессенджера.

  python -m loramsg.diag ports                          список COM-портов
  python -m loramsg.diag serial --port COM3 --loopback  проверка порта и кабеля (перемычка 2–3 на DB9)
  python -m loramsg.diag serial --port COM3 --listen 300 --reply OK
                                                        ждать данных от SH-2 и отвечать (сырой тест канала)
  python -m loramsg.diag server --config configs/host.json
                                                        вход в IOT Vega Server, список БС и устройств
  python -m loramsg.diag server --config configs/host.json --client 1 --send-text Hello --listen 60
                                                        отправить «Hello» в RS-485 SH-2 абонента 1 и ждать ответ
  python -m loramsg.diag config configs/client1.json    проверить конфиг
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as _dt
import json
import sys
import time
from typing import Optional

from .checks import (ConfigError, check_client_config, check_host_config, explain_serial_error,
                     explain_ws_error, list_serial_ports, load_config, normalize_eui, report_config)
from .protocol import FrameParser, SH2_PORT, Sh2Reassembler, sh2_wrap_downlink

OK, WARN, FAIL = "[OK] ", "[!]  ", "[X]  "


def _now() -> str:
    return _dt.datetime.now().strftime("%H:%M:%S")


def _preview(data: bytes) -> str:
    text = data.decode("cp1251", errors="replace").replace("\r", "\\r").replace("\n", "\\n")
    return f"{data.hex(' ')}  «{text}»"


# ---------------------------------------------------------------- ports
def cmd_ports(_args) -> int:
    ports = list_serial_ports()
    if not ports:
        print(f"{WARN}COM-порты не найдены.")
        print("    Windows: Диспетчер устройств → «Порты (COM и LPT)». Если USB-COM адаптер виден как "
              "«Неизвестное устройство» — установите драйвер (CH340, PL2303, FTDI или CP210x).")
        return 1
    print("Найденные последовательные порты:")
    for dev, desc, hwid in ports:
        print(f"  {dev:<14} {desc}  [{hwid}]")
    print("\nПодсказка: отключите и снова подключите USB-COM адаптер и запустите команду ещё раз — "
          "новый порт и есть ваш. Встроенный порт материнской платы обычно COM1.")
    return 0


# ---------------------------------------------------------------- serial
def _open_serial(url: str, baudrate: int):
    import serial

    try:
        return serial.serial_for_url(url, baudrate=baudrate, bytesize=8, parity="N", stopbits=1, timeout=0.05)
    except Exception as exc:
        from .transports import _root_cause

        print(f"{FAIL}{explain_serial_error(_root_cause(exc), url)}")
        return None


def cmd_serial(args) -> int:
    ser = _open_serial(args.port, args.baudrate)
    if ser is None:
        return 2
    print(f"{OK}порт {args.port} открыт: {args.baudrate} бод, 8 бит, без чётности, 1 стоп-бит")
    try:
        if args.loopback:
            return _serial_loopback(ser)
        if args.send:
            ser.write(args.send.encode("cp1251", errors="replace"))
            ser.flush()
            print(f"{_now()} → отправлено: {_preview(args.send.encode('cp1251', errors='replace'))}")
            print("    На конвертере RS485/RS232 при этом должен мигнуть индикатор передачи в линию RS-485.")
        if args.listen:
            return _serial_listen(ser, args.listen, args.reply)
        return 0
    finally:
        ser.close()


def _serial_loopback(ser) -> int:
    probe = b"LoRa-loopback-" + str(int(time.time()) % 10000).encode() + b"\r\n"
    ser.reset_input_buffer()
    ser.write(probe)
    ser.flush()
    got = bytearray()
    end = time.monotonic() + 1.5
    while time.monotonic() < end and len(got) < len(probe):
        got += ser.read(64)
    if bytes(got) == probe:
        print(f"{OK}петля работает: отправленное вернулось без искажений. Порт и кабель до DB9 исправны.")
        print("    Снимите перемычку 2–3 и подключите конвертер.")
        return 0
    if got:
        print(f"{WARN}вернулось не то, что отправили: {_preview(bytes(got))}")
        return 1
    print(f"{FAIL}ничего не вернулось. Если на разъёме DB9 замкнуты контакты 2 и 3 — порт или кабель "
          f"неисправен (или выбран не тот COM-порт). Без перемычки этот тест и не должен проходить.")
    return 1


def _serial_listen(ser, seconds: float, reply: Optional[str]) -> int:
    print(f"Слушаю порт {seconds:.0f} с (Ctrl+C — выход). "
          + (f"На каждую посылку отвечаю «{reply}»." if reply else "Только приём."))
    parser = FrameParser()
    buf = bytearray()
    last = 0.0
    bursts = 0
    end = time.monotonic() + seconds
    try:
        while time.monotonic() < end:
            chunk = ser.read(256)
            now = time.monotonic()
            if chunk:
                buf += chunk
                last = now
                continue
            if buf and now - last > 0.05:
                data = bytes(buf)
                buf.clear()
                bursts += 1
                print(f"{_now()} ← принято {len(data)} Б: {_preview(data)}")
                for f in parser.feed(data):
                    print(f"         это кадр мессенджера: {f.short()}")
                if reply:
                    out = reply.encode("cp1251", errors="replace")
                    ser.write(out)
                    ser.flush()
                    print(f"{_now()} → ответ {len(out)} Б: {_preview(out)}")
    except KeyboardInterrupt:
        pass
    if bursts:
        print(f"{OK}принято посылок: {bursts}. Путь «сервер → БС → SH-2 → RS-485 → этот ПК» работает.")
        return 0
    print(f"{WARN}за {seconds:.0f} с ничего не пришло. Если вы отправляли downlink — проверьте, что модем в "
          f"классе C (внешнее питание), что downlink начинается с 04 и идёт на порт 2, проводку A/B "
          f"и TXD/RXD, скорость порта.")
    return 1


# ---------------------------------------------------------------- server
async def _request(ws, cmd: dict, expect: str, timeout: float = 10.0) -> Optional[dict]:
    await ws.send_json(cmd)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            msg = await ws.receive(timeout=max(0.1, end - time.monotonic()))
        except asyncio.TimeoutError:
            break
        if msg.type.name != "TEXT":
            if msg.type.name in ("CLOSE", "CLOSED", "ERROR"):
                return None
            continue
        obj = json.loads(msg.data)
        if obj.get("cmd") == expect:
            return obj
        if obj.get("cmd") == "rx":
            _print_rx(obj)
    return None


def _ts(ms) -> str:
    if not ms:
        return "—"
    return _dt.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M:%S")


def _print_rx(obj: dict, sh2: Optional[Sh2Reassembler] = None) -> None:
    ptype = str(obj.get("type", ""))
    dev = str(obj.get("devEui", "")).upper()
    port = obj.get("port")
    hexdata = str(obj.get("data", ""))
    line = f"{_now()} {ptype:<16} {dev} порт={port} данные={hexdata or '—'}"
    if "UP" in ptype:
        line += f"  RSSI={obj.get('rssi')} SNR={obj.get('snr')} {obj.get('dr')}"
    if obj.get("packetStatus") and obj.get("packetStatus") != "SUCCESS":
        line += f"  СТАТУС={obj.get('packetStatus')}"
    print(line)
    if sh2 is None or "UP" not in ptype or "REPEAT" in ptype or port != SH2_PORT:
        if port == 195:
            print("         инфо-пакет SH-2 после включения/присоединения (порт 195)")
        return
    try:
        payload = bytes.fromhex(hexdata)
    except ValueError:
        return
    data, note = sh2.feed(dev, payload)
    if data is not None:
        print(f"         ответ устройства из RS-485: {_preview(data)}")
    elif payload and payload[0] == 0x0A:
        print("         пакет состояния SH-2 (0x0A) — модем на связи")
    else:
        print(f"         {note}")


async def _server(args) -> int:
    import aiohttp

    cfg = {}
    if args.config:
        try:
            cfg = load_config(args.config)
        except ConfigError as exc:
            print(f"{FAIL}{exc}")
            return 2
    srv = cfg.get("server", {})
    url = args.url or srv.get("url", "ws://127.0.0.1:8002/")
    login = args.login or srv.get("login", "root")
    password = args.password if args.password is not None else srv.get("password", "")
    expected = {normalize_eui(c["dev_eui"]): c for c in cfg.get("clients", []) if c.get("dev_eui")}
    fport = int(srv.get("fport", SH2_PORT))

    print(f"Подключение к {url} …")
    try:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url, heartbeat=30, timeout=10) as ws:
                print(f"{OK}WebSocket открыт")
                auth = await _request(ws, {"cmd": "auth_req", "login": login, "password": password}, "auth_resp")
                if not auth:
                    print(f"{FAIL}сервер не ответил на auth_req — это точно IOT Vega Server?")
                    return 2
                if not auth.get("status"):
                    err = auth.get("err_string")
                    print(f"{FAIL}вход не выполнен: {err}" +
                          (" — неверный логин или пароль" if err == "invalid_login_or_password" else ""))
                    return 2
                print(f"{OK}вход выполнен как {login}; доступ к устройствам: {auth.get('device_access')}")
                from .transports import auth_problems

                problems = auth_problems(auth, login)
                for p in problems:
                    print(f"{WARN}{p}")
                cmds = auth.get("command_list") or []
                if cmds:
                    print(f"     команды: {', '.join(cmds)}")

                gws = await _request(ws, {"cmd": "get_gateways_req"}, "get_gateways_resp")
                if gws and gws.get("status", True):
                    lst = gws.get("gateway_list", [])
                    if not lst:
                        print(f"{WARN}базовых станций нет. Проверьте server_address/порты в настройках БС, "
                              f"[host] ip и udpPort в settings.conf, брандмауэр (UDP 8001)")
                    for g in lst:
                        state = "в сети" if g.get("active") else f"НЕ в сети (последний раз {_ts(g.get('lastOnline'))})"
                        print(f"{OK if g.get('active') else WARN}БС {g.get('gatewayId')}: {state}, "
                              f"задержка {g.get('latency')} мс, мощность {g.get('maxPower')} дБм")
                else:
                    print(f"{WARN}список БС недоступен ({(gws or {}).get('err_string', 'нет ответа')}) — "
                          f"дайте пользователю право get_gateways или посмотрите в AdminTool")

                devs = await _request(ws, {"cmd": "get_devices_req"}, "get_devices_resp")
                seen = set()
                if devs and devs.get("status", True):
                    lst = devs.get("devices_list", [])
                    print(f"Устройств, видимых пользователю {login}: {len(lst)}")
                    for d in lst:
                        eui = normalize_eui(d.get("devEui", ""))
                        seen.add(eui)
                        mark = OK
                        notes = []
                        if d.get("class") and d.get("class") != "CLASS_C":
                            mark = WARN
                            notes.append(f"класс {d.get('class')} — для прозрачного режима нужен CLASS_C")
                        if d.get("useDownlinkQueueClassC"):
                            notes.append("включена очередь downlink класса C — лучше выключить")
                        act = "OTAA" if d.get("OTAA") else ("ABP" if d.get("ABP") else "?")
                        joined = _ts((d.get("OTAA") or {}).get("last_join_ts")) if act == "OTAA" else "—"
                        who = expected.get(eui, {}).get("name")
                        print(f"{mark}{eui} «{d.get('devName', '')}» {act} {d.get('class', '')} "
                              f"RX2 DR{d.get('drRx2', '?')} join: {joined} последние данные: {_ts(d.get('last_data_ts'))} "
                              f"RSSI {d.get('lastRssi', '—')} SNR {d.get('lastSnr', '—')}"
                              + (f"  ← {who}" if who else ""))
                        for n in notes:
                            print(f"     {WARN}{n}")
                else:
                    print(f"{WARN}список устройств недоступен ({(devs or {}).get('err_string', 'нет ответа')}) — "
                          f"дайте пользователю право get_devices")
                if expected and seen:
                    for eui, c in expected.items():
                        if eui not in seen:
                            print(f"{FAIL}{c.get('name', eui)}: DevEUI {eui} из конфига не найден на сервере "
                                  f"(не зарегистрирован, опечатка или у пользователя нет доступа)")

                target = None
                if args.client is not None:
                    match = [c for c in cfg.get("clients", []) if int(c.get("id", -1)) == args.client]
                    if not match:
                        print(f"{FAIL}в конфиге нет абонента с id={args.client}")
                        return 2
                    target = normalize_eui(match[0]["dev_eui"])
                elif args.dev:
                    target = normalize_eui(args.dev)
                if args.send_text is not None or args.send_hex is not None:
                    if not target:
                        print(f"{FAIL}укажите --client N или --dev DEVEUI")
                        return 2
                    data = (bytes.fromhex(args.send_hex) if args.send_hex is not None
                            else args.send_text.encode("cp1251", errors="replace"))
                    payload = sh2_wrap_downlink(data)
                    resp = await _request(ws, {"cmd": "send_data_req", "data_list": [
                        {"devEui": target, "data": payload.hex(), "port": fport, "ack": False}]}, "send_data_resp")
                    st = (resp or {}).get("append_status") or [{}]
                    if resp and resp.get("status") and st[0].get("status", True):
                        print(f"{OK}{_now()} downlink поставлен: {target} порт {fport} данные {payload.hex()} "
                              f"(04 = «передать в RS-485»)")
                        print("     На удалённом ПК должны появиться байты: "
                              f"{_preview(data)}")
                    else:
                        print(f"{FAIL}сервер отклонил downlink: {resp}")
                        return 1
                if args.listen:
                    print(f"Слушаю онлайн-сообщения {args.listen:.0f} с (Ctrl+C — выход)…")
                    sh2 = Sh2Reassembler()
                    end = time.monotonic() + args.listen
                    got = 0
                    while time.monotonic() < end:
                        try:
                            msg = await ws.receive(timeout=max(0.1, end - time.monotonic()))
                        except asyncio.TimeoutError:
                            break
                        if msg.type.name != "TEXT":
                            if msg.type.name in ("CLOSE", "CLOSED", "ERROR"):
                                print(f"{FAIL}сервер закрыл соединение")
                                return 1
                            continue
                        obj = json.loads(msg.data)
                        if obj.get("cmd") != "rx":
                            continue
                        if target and normalize_eui(obj.get("devEui", "")) != target:
                            continue
                        got += 1
                        _print_rx(obj, sh2)
                    if not got:
                        print(f"{WARN}за {args.listen:.0f} с сообщений не было" +
                              (" (онлайн-приём у пользователя выключен — см. выше)" if problems else ""))
                return 0 if not problems else 1
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        print(f"{FAIL}{explain_ws_error(exc, url)}")
        return 2


def cmd_server(args) -> int:
    try:
        return asyncio.run(_server(args))
    except KeyboardInterrupt:
        return 0


# ---------------------------------------------------------------- config
def cmd_config(args) -> int:
    rc = 0
    for path in args.paths:
        try:
            cfg = load_config(path)
        except ConfigError as exc:
            print(f"{FAIL}{exc}")
            rc = 2
            continue
        role = "хост" if "server" in cfg else "абонент"
        errors, warnings = (check_host_config if "server" in cfg else check_client_config)(cfg)
        if report_config(errors, warnings, path):
            print(f"{OK}{path}: конфиг ({role}) в порядке")
        else:
            rc = 2
    return rc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m loramsg.diag", description="Диагностика LoRa-мессенджера",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("ports", help="список COM-портов")

    sp = sub.add_parser("serial", help="проверка COM-порта / линии к SH-2")
    sp.add_argument("--port", required=True, help="COM3, /dev/ttyUSB0 или socket://IP:PORT")
    sp.add_argument("--baudrate", type=int, default=9600)
    sp.add_argument("--loopback", action="store_true", help="тест петли: замкните контакты 2 и 3 на DB9")
    sp.add_argument("--send", help="отправить текст в порт")
    sp.add_argument("--listen", type=float, default=0, help="слушать порт N секунд")
    sp.add_argument("--reply", help="на каждую принятую посылку отвечать этим текстом")

    sv = sub.add_parser("server", help="проверка IOT Vega Server, БС и устройств")
    sv.add_argument("--config", help="configs/host.json — взять адрес, логин, пароль и DevEUI оттуда")
    sv.add_argument("--url")
    sv.add_argument("--login")
    sv.add_argument("--password")
    sv.add_argument("--client", type=int, help="абонент (id из конфига) для --send-text/--listen")
    sv.add_argument("--dev", help="DevEUI для --send-text/--listen")
    sv.add_argument("--send-text", help="отправить текст в RS-485 модема (downlink 04+текст на порт 2)")
    sv.add_argument("--send-hex", help="то же, данные в hex")
    sv.add_argument("--listen", type=float, default=0, help="слушать онлайн-сообщения N секунд")

    cp = sub.add_parser("config", help="проверить файлы конфигурации")
    cp.add_argument("paths", nargs="+")

    args = ap.parse_args(argv)
    if args.cmd is None:
        ap.print_help()
        return 0
    return {"ports": cmd_ports, "serial": cmd_serial, "server": cmd_server, "config": cmd_config}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
