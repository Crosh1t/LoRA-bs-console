"""Симулятор без железа: «IOT Vega Server» (тот же WebSocket JSON API) + БС + модемы Вега SH-2.

Каждый виртуальный SH-2 открывает TCP-порт, изображающий его линию RS-485. Клиентское
приложение подключается к нему как к COM-порту через URL pyserial "socket://127.0.0.1:7001"
(точно так же оно работало бы через SNR-Eth-RS232_C).

Модель SH-2 в прозрачном режиме (класс C):
  downlink порт 2, тип 0x04 → байты выдаются в RS-485 → модем ждёт ответ устройства
  response_window секунд → ответ режется на пакеты 0x0D по 39 байт → uplink порт 2.
Моделируются: время в эфире, дьюти-цикл модема и БС, потери пакетов, RSSI/SNR.

Запуск:  python -m loramsg.sim --config configs/sim.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import time
from typing import Dict, Optional, Set

from aiohttp import WSMsgType, web

from .lora import RU864_DR, DutyCycle, airtime, max_payload
from .protocol import SH2_PORT, sh2_make_uplinks, sh2_unwrap_downlink

log = logging.getLogger("loramsg.sim")

SIM_DEFAULTS = {
    "ws": {"host": "127.0.0.1", "port": 8002, "path": "/"},
    "login": "root",
    "password": "123",
    "time_scale": 1.0,
    "loss_up": 0.0,
    "loss_down": 0.0,
    "up_dr": 0,
    "rx2_dr": 0,
    "device_duty": 0.10,
    "gateway_duty": 0.10,
    "response_window": 1.5,
    "byte_gap": 0.1,
    "unsolicited": False,     # пересылать ли данные, пришедшие в RS-485 без запроса (не подтверждено для SH-2)
    "gateway_id": "98F07BFFFEA75558",
    "seed": None,
}


class SimModem:
    def __init__(self, net: "SimNetwork", dev_eui: str, tcp_port: int, rssi: float, snr: float) -> None:
        self.net = net
        self.dev_eui = dev_eui.upper()
        self.tcp_port = tcp_port
        self.rssi, self.snr = rssi, snr
        self.writer: Optional[asyncio.StreamWriter] = None
        self.window_until = 0.0
        self.buf = bytearray()
        self.last_byte = 0.0
        self.fcnt_up = 0
        self.duty = DutyCycle(net.cfg["device_duty"], net.scale)
        self.up_queue: "asyncio.Queue[bytes]" = asyncio.Queue()
        self.stats = {"down_rx": 0, "down_lost": 0, "up_tx": 0, "up_lost": 0}

    async def start(self) -> None:
        await asyncio.start_server(self._on_conn, "127.0.0.1", self.tcp_port)
        asyncio.create_task(self._uplink_worker())
        asyncio.create_task(self._collector())

    async def _on_conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self.writer is not None:
            self.writer.close()
        self.writer = writer
        log.info("SH-2 %s: к RS-485 подключено устройство", self.dev_eui)
        try:
            while True:
                data = await reader.read(256)
                if not data:
                    break
                now = time.monotonic()
                if now <= self.window_until or self.net.cfg["unsolicited"]:
                    self.buf += data
                    self.last_byte = now
                # иначе модем игнорирует «незапрошенные» байты
        finally:
            if self.writer is writer:
                self.writer = None

    async def _collector(self) -> None:
        gap = max(self.net.cfg["byte_gap"] * self.net.scale, 0.02)
        while True:
            await asyncio.sleep(max(0.005, gap / 2))
            if self.buf and time.monotonic() - self.last_byte >= gap:
                data, self.buf = bytes(self.buf), bytearray()
                self.window_until = 0.0
                for pkt in sh2_make_uplinks(data):
                    await self.up_queue.put(pkt)

    async def on_downlink(self, payload: bytes) -> None:
        data = sh2_unwrap_downlink(payload)
        if data is None:
            return
        self.stats["down_rx"] += 1
        if self.writer is None:
            return
        self.window_until = time.monotonic() + max(self.net.cfg["response_window"] * self.net.scale, 0.3)
        self.writer.write(data)
        await self.writer.drain()

    async def _uplink_worker(self) -> None:
        sf, bw, _ = RU864_DR[self.net.cfg["up_dr"]]
        while True:
            pkt = await self.up_queue.get()
            toa = airtime(len(pkt), sf, bw)
            await self.duty.acquire(toa)
            await asyncio.sleep(toa * self.net.scale)
            self.fcnt_up += 1
            if self.net.rng.random() < self.net.cfg["loss_up"]:
                self.stats["up_lost"] += 1
                log.info("SH-2 %s: uplink fcnt=%d потерян в эфире", self.dev_eui, self.fcnt_up)
                continue
            self.stats["up_tx"] += 1
            self.net.publish_rx({
                "cmd": "rx", "devEui": self.dev_eui, "appEui": "0000000000000001",
                "ts": int(time.time() * 1000), "gatewayId": self.net.cfg["gateway_id"], "ack": False,
                "fcnt": self.fcnt_up, "port": SH2_PORT, "data": pkt.hex(), "freq": 868900000,
                "dr": f"SF{sf} BW{bw // 1000} 4/5", "rssi": round(self.rssi + self.net.rng.uniform(-3, 3)),
                "snr": round(self.snr + self.net.rng.uniform(-1.5, 1.5), 1), "type": "UNCONF_UP"})


class SimNetwork:
    def __init__(self, cfg: dict) -> None:
        self.cfg = {**SIM_DEFAULTS, **cfg}
        self.scale = float(self.cfg["time_scale"])
        self.rng = random.Random(self.cfg["seed"])
        self.modems: Dict[str, SimModem] = {}
        for i, d in enumerate(self.cfg["devices"]):
            m = SimModem(self, d["dev_eui"], int(d["rs485_port"]), d.get("rssi", -95 - 6 * i), d.get("snr", 6 - 2 * i))
            self.modems[m.dev_eui] = m
        self.sockets: Set[web.WebSocketResponse] = set()
        self.gw_duty = DutyCycle(self.cfg["gateway_duty"], self.scale)
        self.gw_lock = asyncio.Lock()
        self.fcnt_down: Dict[str, int] = {}

    def publish_rx(self, obj: dict) -> None:
        data = json.dumps(obj)
        for ws in list(self.sockets):
            if not ws.closed:
                asyncio.ensure_future(ws.send_str(data))

    async def _transmit(self, dev: str, payload: bytes) -> None:
        sf, bw, _ = RU864_DR[self.cfg["rx2_dr"]]
        toa = airtime(len(payload), sf, bw)
        async with self.gw_lock:
            await self.gw_duty.acquire(toa)
            await asyncio.sleep(toa * self.scale)
        self.fcnt_down[dev] = self.fcnt_down.get(dev, 0) + 1
        self.publish_rx({"cmd": "rx", "devEui": dev, "appEui": "0000000000000001", "ts": int(time.time() * 1000),
                         "gatewayId": self.cfg["gateway_id"], "ack": False, "fcnt": self.fcnt_down[dev],
                         "port": SH2_PORT, "data": payload.hex(), "freq": 869100000,
                         "dr": f"SF{sf} BW{bw // 1000} 4/5", "type": "UNCONF_DOWN", "packetStatus": "SUCCESS"})
        modem = self.modems[dev]
        if self.rng.random() < self.cfg["loss_down"]:
            modem.stats["down_lost"] += 1
            log.info("БС → %s: downlink потерян в эфире", dev)
            return
        await modem.on_downlink(payload)

    async def _ws_handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        authed = False
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                req = json.loads(msg.data)
            except ValueError:
                await ws.send_json({"err_string": "invalid_json_msg"})
                continue
            cmd = req.get("cmd")
            if cmd is None:
                await ws.send_json({"err_string": "cmd_not_found", "string": msg.data})
            elif cmd == "auth_req":
                ok = (str(req.get("login", "")).lower() == self.cfg["login"].lower()
                      and req.get("password") == self.cfg["password"])
                if ok:
                    authed = True
                    self.sockets.add(ws)
                    await ws.send_json({"cmd": "auth_resp", "status": True, "token": "0" * 32,
                                        "device_access": "FULL", "consoleEnable": False,
                                        "command_list": ["get_data", "send_data", "get_devices",
                                                         "get_gateways"],
                                        "rx_settings": {"unsolicited": True, "direction": "ALL",
                                                        "withMacCommands": False}})
                else:
                    await ws.send_json({"cmd": "auth_resp", "status": False,
                                        "err_string": "invalid_login_or_password"})
            elif cmd == "ping_req":
                await ws.send_json({"cmd": "ping_resp"})
            elif not authed:
                await ws.send_json({"cmd": cmd.replace("_req", "_resp"), "status": False,
                                    "err_string": "inaccessible_command"})
            elif cmd == "send_data_req":
                statuses = []
                for item in req.get("data_list", []):
                    dev = str(item.get("devEui", "")).upper()
                    try:
                        payload = bytes.fromhex(item.get("data", ""))
                    except ValueError:
                        payload = None
                    ok = (dev in self.modems and payload is not None and 1 <= int(item.get("port", 0)) <= 223
                          and len(payload) <= max_payload(self.cfg["rx2_dr"]))
                    statuses.append({"devEui": dev, "status": ok})
                    if ok:
                        asyncio.create_task(self._transmit(dev, payload))
                await ws.send_json({"cmd": "send_data_resp", "status": True, "append_status": statuses})
            elif cmd == "get_gateways_req":
                await ws.send_json({"cmd": "get_gateways_resp", "status": True, "gateway_list": [
                    {"gatewayId": self.cfg["gateway_id"], "extraInfo": "симулятор БС-2.2", "active": True,
                     "latency": 5, "downlinkChannel": 0, "maxPower": 14, "rxOnly": False}]})
            elif cmd == "get_devices_req":
                sf, bw, _ = RU864_DR[self.cfg["rx2_dr"]]
                await ws.send_json({"cmd": "get_devices_resp", "status": True, "devices_list": [
                    {"devEui": m.dev_eui, "devName": f"SH-2 sim {i + 1}", "class": "CLASS_C",
                     "OTAA": {"appEui": "0000000000000001", "appKey": "0" * 32, "last_join_ts": 0},
                     "drRx2": self.cfg["rx2_dr"], "freqRx2": 869100000, "adr": True,
                     "lastRssi": round(m.rssi), "lastSnr": m.snr, "fcnt_up": m.fcnt_up,
                     "useDownlinkQueueClassC": False}
                    for i, m in enumerate(self.modems.values())]})
            else:
                await ws.send_json({"cmd": cmd, "err_string": "unknown_cmd"})
        self.sockets.discard(ws)
        return ws

    async def start(self) -> web.AppRunner:
        app = web.Application()
        app.router.add_get(self.cfg["ws"]["path"], self._ws_handler)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, self.cfg["ws"]["host"], int(self.cfg["ws"]["port"])).start()
        for m in self.modems.values():
            await m.start()
        log.info("симулятор: сервер ws://%s:%s%s, модемы: %s", self.cfg["ws"]["host"], self.cfg["ws"]["port"],
                 self.cfg["ws"]["path"], ", ".join(f"{m.dev_eui}@tcp:{m.tcp_port}" for m in self.modems.values()))
        return runner

    def stats(self) -> Dict[str, dict]:
        return {k: dict(m.stats) for k, m in self.modems.items()}


async def _amain(cfg: dict) -> None:
    net = SimNetwork(cfg)
    await net.start()
    await asyncio.Event().wait()


def main() -> None:
    ap = argparse.ArgumentParser(description="Симулятор LoRaWAN-сети (Vega Server + SH-2)")
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with open(args.config, encoding="utf-8") as fh:
        asyncio.run(_amain(json.load(fh)))


if __name__ == "__main__":
    main()
