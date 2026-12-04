"""Транспорты: сетевой сервер LoRaWAN (для хоста) и последовательный порт (для абонента)."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import threading
from dataclasses import dataclass
from typing import Callable, Optional

import aiohttp

from .checks import AUTH_ERRORS, explain_serial_error, explain_ws_error

log = logging.getLogger("loramsg.transport")


def auth_problems(auth_resp: dict, login: str) -> list:
    """Что в правах пользователя Vega Server помешает мессенджеру."""
    out = []
    rx = auth_resp.get("rx_settings") or {}
    if not rx.get("unsolicited", False):
        out.append(f"у пользователя {login} выключен «Онлайн-приём» (rx_settings.unsolicited) — "
                   f"uplink не будут приходить; включите его в AdminTool (направление UPLINK или ALL)")
    elif rx.get("direction") == "DOWNLINK":
        out.append(f"у пользователя {login} онлайн-приём только DOWNLINK — поставьте UPLINK или ALL")
    cmds = auth_resp.get("command_list")
    if isinstance(cmds, list) and cmds and "send_data" not in cmds:
        out.append(f"у пользователя {login} нет права send_data — хост не сможет отправлять downlink")
    return out


@dataclass
class UplinkMeta:
    rssi: Optional[float] = None
    snr: Optional[float] = None
    dr: Optional[str] = None
    fcnt: Optional[int] = None
    gateway: Optional[str] = None
    freq: Optional[int] = None


UplinkHandler = Callable[[str, bytes, UplinkMeta], None]
StatusHandler = Callable[[str, bool], None]


class VegaServerTransport:
    """Клиент WebSocket JSON API IOT Vega Server (API VEGA-LoRa rev23).

    Использует команды auth_req / send_data_req и онлайн-сообщения "rx".
    Пользователю на сервере нужны права send_data и включённая онлайн-рассылка
    (rx_settings.unsolicited = true, direction UPLINK или ALL)."""

    name = "IOT Vega Server"

    def __init__(self, url: str, login: str, password: str, fport: int = 2,
                 on_uplink: Optional[UplinkHandler] = None, on_status: Optional[StatusHandler] = None,
                 on_downlink_status: Optional[Callable[[str, str], None]] = None) -> None:
        self.url = url
        self.login = login
        self.password = password
        self.fport = fport
        self.on_uplink = on_uplink or (lambda *a: None)
        self.on_status = on_status or (lambda *a: None)
        self.on_downlink_status = on_downlink_status or (lambda *a: None)
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._pending: "asyncio.Queue[asyncio.Future]" = asyncio.Queue()
        self._send_lock = asyncio.Lock()
        self.connected = asyncio.Event()
        self.auth_error: Optional[str] = None
        self.last_error = ""

    async def run(self) -> None:
        backoff = 1.0
        while True:
            self.auth_error = None
            try:
                async with aiohttp.ClientSession() as s:
                    async with s.ws_connect(self.url, heartbeat=30) as ws:
                        self._ws = ws
                        await ws.send_json({"cmd": "auth_req", "login": self.login, "password": self.password})
                        async for msg in ws:
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                continue
                            try:
                                obj = json.loads(msg.data)
                            except ValueError:
                                continue
                            self._handle(obj)
                            backoff = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                reason = explain_ws_error(exc, self.url)
            else:
                reason = "сервер закрыл соединение"
            self._ws = None
            self.connected.clear()
            self._fail_pending()
            if self.auth_error:
                reason = self.auth_error
                backoff = 30
            self.on_status(f"{reason}; повтор через {backoff:.0f} с", False)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)

    def _fail_pending(self) -> None:
        while not self._pending.empty():
            fut = self._pending.get_nowait()
            if not fut.done():
                fut.set_result(False)

    def _handle(self, obj: dict) -> None:
        cmd = obj.get("cmd")
        if cmd == "auth_resp":
            if obj.get("status"):
                self.auth_error = None
                for problem in auth_problems(obj, self.login):
                    log.warning("Vega Server: %s", problem)
                    self.on_status(problem, False)
                self.connected.set()
                self.on_status(f"авторизован на {self.url} как {self.login}", True)
            else:
                err = str(obj.get("err_string"))
                self.auth_error = "ошибка входа: " + AUTH_ERRORS.get(err, err)
                self.on_status(self.auth_error, False)
                if self._ws is not None:
                    asyncio.ensure_future(self._ws.close())
        elif cmd == "rx":
            ptype = str(obj.get("type", ""))
            if "DOWN" in ptype:
                status = obj.get("packetStatus")
                if status and status != "SUCCESS":
                    self.on_downlink_status(obj.get("devEui", ""), status)
                return
            if "UP" not in ptype or "REPEAT" in ptype:
                return  # повторы uplink в классе C и прозрачном режиме игнорируются (см. API rev23)
            if obj.get("port") != self.fport:
                return
            try:
                data = bytes.fromhex(obj.get("data", ""))
            except ValueError:
                return
            meta = UplinkMeta(rssi=obj.get("rssi"), snr=obj.get("snr"), dr=obj.get("dr"),
                              fcnt=obj.get("fcnt"), gateway=obj.get("gatewayId"), freq=obj.get("freq"))
            self.on_uplink(str(obj.get("devEui", "")).upper(), data, meta)
        elif cmd == "send_data_resp":
            if not self._pending.empty():
                fut = self._pending.get_nowait()
                ok = bool(obj.get("status")) and all(a.get("status", False) for a in obj.get("append_status", []))
                if not ok:
                    errs = [str(a.get("err_string", "")) for a in obj.get("append_status", []) if not a.get("status")]
                    errs = [e for e in errs + [str(obj.get("err_string", ""))] if e and e != "None"]
                    hint = {"inaccessible_devEui": "у пользователя нет доступа к этому устройству",
                            "inaccessible_command": "у пользователя нет права send_data",
                            "invalidDevEui": "устройство не зарегистрировано на сервере"}
                    self.last_error = "; ".join(f"{e} ({hint[e]})" if e in hint else e for e in errs) or str(obj)
                if not fut.done():
                    fut.set_result(ok)
        elif "err_string" in obj:
            log.warning("Vega Server: %s", obj)

    async def send(self, dev_eui: str, data: bytes) -> bool:
        async with self._send_lock:
            self.last_error = ""
            if self._ws is None or not self.connected.is_set():
                self.last_error = "нет соединения с сервером"
                return False
            fut = asyncio.get_running_loop().create_future()
            await self._pending.put(fut)
            await self._ws.send_json({"cmd": "send_data_req", "data_list": [
                {"devEui": dev_eui, "data": data.hex(), "port": self.fport, "ack": False}]})
            try:
                return await asyncio.wait_for(fut, 10)
            except asyncio.TimeoutError:
                self.last_error = "сервер не ответил на send_data_req за 10 с"
                return False


class ChirpStackMqttTransport:
    """Интеграция ChirpStack v4 через MQTT (требуется paho-mqtt>=2.0).

    uplink:   application/<app_id>/device/<devEui>/event/up   (JSON, data в base64)
    downlink: application/<app_id>/device/<devEui>/command/down"""

    name = "ChirpStack MQTT"

    def __init__(self, host: str, port: int, application_id: str, username: str = "", password: str = "",
                 fport: int = 2, on_uplink: Optional[UplinkHandler] = None,
                 on_status: Optional[StatusHandler] = None, **_: object) -> None:
        import paho.mqtt.client as mqtt  # необязательная зависимость

        self._mqtt = mqtt
        self.host, self.port, self.app_id = host, port, application_id
        self.fport = fport
        self.on_uplink = on_uplink or (lambda *a: None)
        self.on_status = on_status or (lambda *a: None)
        self.connected = asyncio.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        if username:
            self._client.username_pw_set(username, password)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        client.subscribe(f"application/{self.app_id}/device/+/event/up")
        self._loop.call_soon_threadsafe(self.connected.set)
        self._loop.call_soon_threadsafe(self.on_status, f"MQTT {self.host}:{self.port} подключён", True)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self._loop.call_soon_threadsafe(self.connected.clear)
        self._loop.call_soon_threadsafe(self.on_status, "MQTT отключён", False)

    def _on_message(self, client, userdata, msg):
        try:
            obj = json.loads(msg.payload)
        except ValueError:
            return
        if obj.get("fPort") != self.fport:
            return
        info = (obj.get("rxInfo") or [{}])[0]
        meta = UplinkMeta(rssi=info.get("rssi"), snr=info.get("snr"), fcnt=obj.get("fCnt"),
                          dr=f"DR{obj.get('dr')}" if obj.get("dr") is not None else None)
        dev = str((obj.get("deviceInfo") or {}).get("devEui", "")).upper()
        data = base64.b64decode(obj.get("data", "") or "")
        self._loop.call_soon_threadsafe(self.on_uplink, dev, data, meta)

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._client.connect_async(self.host, self.port)
        self._client.loop_start()
        try:
            await asyncio.Event().wait()
        finally:
            self._client.loop_stop()

    async def send(self, dev_eui: str, data: bytes) -> bool:
        topic = f"application/{self.app_id}/device/{dev_eui.lower()}/command/down"
        payload = json.dumps({"devEui": dev_eui.lower(), "confirmed": False, "fPort": self.fport,
                              "data": base64.b64encode(data).decode()})
        info = self._client.publish(topic, payload)
        return info.rc == self._mqtt.MQTT_ERR_SUCCESS


def _root_cause(exc: BaseException) -> BaseException:
    """pyserial заворачивает ошибки ОС в SerialException — достаём исходную."""
    seen = exc
    while seen.__cause__ is not None or seen.__context__ is not None:
        seen = seen.__cause__ or seen.__context__
    return seen if isinstance(seen, OSError) else exc


class SerialLink:
    """COM-порт абонента (RS-232 / USB-RS485 / TCP через SNR-Eth-RS232_C).

    url: "COM3", "/dev/ttyUSB0" или "socket://192.168.1.200:8000" (pyserial serial_for_url)."""

    def __init__(self, url: str, baudrate: int = 9600, on_data: Optional[Callable[[bytes], None]] = None,
                 on_status: Optional[StatusHandler] = None) -> None:
        self.url = url
        self.baudrate = baudrate
        self.on_data = on_data or (lambda b: None)
        self.on_status = on_status or (lambda *a: None)
        self._ser = None
        self._lock = threading.Lock()
        self.connected = asyncio.Event()

    def _open(self):
        import serial

        return serial.serial_for_url(self.url, baudrate=self.baudrate, bytesize=8, parity="N",
                                     stopbits=1, timeout=0.05)

    def _reader(self, loop: asyncio.AbstractEventLoop, stop: threading.Event) -> None:
        import time as _t

        last_err = None
        while not stop.is_set():
            try:
                ser = self._open()
            except Exception as exc:
                text = explain_serial_error(_root_cause(exc), self.url)
                if text != last_err:
                    loop.call_soon_threadsafe(self.on_status, text + " (повтор каждые 2 с)", False)
                    last_err = text
                _t.sleep(2)
                continue
            last_err = None
            with self._lock:
                self._ser = ser
            loop.call_soon_threadsafe(self.connected.set)
            loop.call_soon_threadsafe(self.on_status, f"порт {self.url} открыт ({self.baudrate} 8N1)", True)
            try:
                while not stop.is_set():
                    chunk = ser.read(256)
                    if chunk:
                        loop.call_soon_threadsafe(self.on_data, chunk)
            except Exception as exc:
                loop.call_soon_threadsafe(self.on_status, f"ошибка порта: {exc}", False)
            finally:
                with self._lock:
                    self._ser = None
                loop.call_soon_threadsafe(self.connected.clear)
                try:
                    ser.close()
                except Exception:
                    pass
            _t.sleep(1)

    async def run(self) -> None:
        stop = threading.Event()
        loop = asyncio.get_running_loop()
        th = threading.Thread(target=self._reader, args=(loop, stop), daemon=True)
        th.start()
        try:
            await asyncio.Event().wait()
        finally:
            stop.set()

    async def write(self, data: bytes) -> bool:
        def _w() -> bool:
            with self._lock:
                if self._ser is None:
                    return False
                self._ser.write(data)
                self._ser.flush()
                return True

        try:
            return await asyncio.get_running_loop().run_in_executor(None, _w)
        except Exception as exc:
            log.warning("запись в порт не удалась: %s", exc)
            return False


def make_server_transport(cfg: dict, on_uplink: UplinkHandler, on_status: StatusHandler,
                          on_downlink_status=None):
    kind = cfg.get("type", "vega")
    if kind == "vega":
        return VegaServerTransport(cfg["url"], cfg.get("login", "root"), cfg.get("password", ""),
                                   cfg.get("fport", 2), on_uplink, on_status, on_downlink_status)
    if kind == "chirpstack":
        return ChirpStackMqttTransport(cfg.get("host", "127.0.0.1"), int(cfg.get("port", 1883)),
                                       cfg["application_id"], cfg.get("username", ""), cfg.get("password", ""),
                                       cfg.get("fport", 2), on_uplink, on_status)
    raise ValueError(f"неизвестный тип сервера: {kind}")
