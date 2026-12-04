"""Клиентское приложение удалённого ПК: обмен через модем Вега SH-2 по COM-порту
(RS-232 → конвертер → RS-485, USB-RS485 или TCP через SNR-Eth-RS232_C).

Запуск:  python -m loramsg.client --config configs/client1.json
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import time
from typing import Dict, List, Tuple

from .checks import ConfigError, check_client_config, load_config, report_config, run_main
from .lora import RU864_DR, DutyCycle, airtime
from .protocol import (BROADCAST, CLIENT_IDS, FRAME_OVERHEAD, FT, HOST_ID, Frame, FrameParser,
                       max_message_bytes)
from .session import Link, LinkEvent, OutMsg
from .transports import SerialLink
from .webui import ChatCore

DEFAULTS = {
    "web": {"host": "127.0.0.1", "port": 8081},
    "serial": {"url": "COM3", "baudrate": 9600},
    "mode": "poll",            # poll — отвечаем только на запросы хоста (прозрачный режим SH-2)
    "mtu_up": 39,              # кадр целиком помещается в один uplink-пакет SH-2 (≤ 39 Б данных)
    "retry_timeout": "auto",   # poll: повтор при следующем опросе; push: эфир туда-обратно + запас
    "response_margin": 8.0,
    "max_sends": 8,
    "answer_idle": True,       # отвечать IDLE на опрос, если нечего передать (хост видит, что ПК в сети)
    "push_dr": 0,              # для режима push: DR для оценки эфира
    "device_duty": 0.10,
    "time_scale": 1.0,
    "history_file": None,
    "peer_names": {},
}


class ClientApp(ChatCore):
    role = "client"

    def __init__(self, cfg: dict) -> None:
        self.cfg = {**DEFAULTS, **cfg}
        c = self.cfg
        self.my_id = int(c["id"])
        if self.my_id not in CLIENT_IDS:
            raise ValueError("id абонента должен быть 1..4")
        super().__init__(c.get("title", f"Абонент {self.my_id}"), c.get("history_file"))
        self.mode = c["mode"]
        self.time_scale = float(c["time_scale"])
        if c["retry_timeout"] != "auto":
            retry = float(c["retry_timeout"])
        elif self.mode == "poll":
            retry = 0.0
        else:
            sf, bw, _ = RU864_DR.get(int(c["push_dr"]), RU864_DR[0])
            margin = max(float(c["response_margin"]) * self.time_scale, min(1.0, float(c["response_margin"])))
            retry = 2 * (2 * airtime(int(c["mtu_up"]) + 7, sf, bw) * self.time_scale + margin)
        self.link = Link(self.my_id, HOST_ID, int(c["mtu_up"]), retry_timeout=retry,
                         max_sends=int(c["max_sends"]))
        self.parser = FrameParser()
        self._unparsed = bytearray()
        self.serial = SerialLink(c["serial"]["url"], int(c["serial"].get("baudrate", 9600)),
                                 on_data=self.on_serial_data, on_status=self.on_serial_status)
        self.duty = DutyCycle(float(c["device_duty"]), self.time_scale)
        self.wake = asyncio.Event()
        self.serial_ok = False
        self.serial_status = "открытие порта…"
        self.last_host_contact = None
        self.sent_index: Dict[Tuple[int, int], str] = {}
        self.names = {HOST_ID: "Хост", BROADCAST: "Все"}
        for k, v in c["peer_names"].items():
            self.names[int(k)] = v
        for cid in CLIENT_IDS:
            self.names.setdefault(cid, f"Абонент {cid}")
        self.frames_rx = 0
        self.frames_tx = 0

    # ------------------------------------------------------------ UI
    def info(self) -> dict:
        return {"id": self.my_id, "mode": self.mode, "serial": self.serial.url, "serial_ok": self.serial_ok,
                "serial_status": self.serial_status, "last_host_contact": self.last_host_contact,
                "max_message_bytes": max_message_bytes(int(self.cfg["mtu_up"])), "queue": len(self.link.out),
                "chunk": int(self.cfg["mtu_up"]) - FRAME_OVERHEAD,
                "frames_rx": self.frames_rx, "frames_tx": self.frames_tx, "crc_errors": self.parser.crc_errors}

    def peers(self) -> List[dict]:
        out = [{"id": HOST_ID, "name": self.names[HOST_ID], "online": self.last_host_contact is not None},
               {"id": BROADCAST, "name": "Все абоненты", "online": True}]
        for cid in CLIENT_IDS:
            if cid != self.my_id:
                out.append({"id": cid, "name": self.names[cid], "online": None})
        return out

    def send_text(self, dst: int, text: str) -> dict:
        text = text.strip()
        if not text:
            raise ValueError("пустое сообщение")
        if dst == self.my_id or not (dst == HOST_ID or dst == BROADCAST or dst in CLIENT_IDS):
            raise ValueError("недопустимый получатель")
        uid = f"c{self.my_id}-{time.time_ns()}"
        msg = self.link.enqueue(text, self.my_id, dst, meta={"ui": uid})
        self.sent_index[(dst, msg.msg_id)] = uid
        rec = self.upsert_message({"uid": uid, "src": self.my_id, "dst": dst, "text": text, "dir": "out",
                                   "status": "queued", "fragments": msg.total})
        self.wake.set()
        self.push_peers()
        return rec

    # ------------------------------------------------------------ порт
    def on_serial_status(self, text: str, ok: bool) -> None:
        self.serial_ok, self.serial_status = ok, text
        self.add_log(text, "info" if ok else "warn")
        self.push_peers()

    def _check_unparsed(self, size: int) -> None:
        if len(self._unparsed) != size or not self._unparsed:
            return
        data, self._unparsed = bytes(self._unparsed), bytearray()
        text = data.decode("cp1251", errors="replace")
        self.add_log(f"из порта пришло {len(data)} Б, но это не кадр мессенджера: {data[:48].hex(' ')} "
                     f"«{text[:48]}». Если это ваш ручной тест — связь работает; если мусор — сверьте "
                     f"скорость/чётность порта с настройкой SH-2", "warn")

    def on_serial_data(self, chunk: bytes) -> None:
        frames = self.parser.feed(chunk)
        if frames:
            self._unparsed = bytearray()
        else:
            self._unparsed += chunk
            del self._unparsed[:-512]
            asyncio.get_running_loop().call_later(1.0, self._check_unparsed, len(self._unparsed))
        for f in frames:
            if f.dst not in (self.my_id, BROADCAST) or f.src not in (HOST_ID,) + CLIENT_IDS:
                continue
            self.frames_rx += 1
            self.last_host_contact = time.time()
            self.add_log(f"⇩ {f.short()}", "debug")
            for ev in self.link.on_frame(f):
                self._handle_event(ev)
            if self.mode == "poll":
                asyncio.ensure_future(self._respond())
            else:
                self.wake.set()
        self.push_peers()

    async def _send_frame(self, f: Frame) -> None:
        ok = await self.serial.write(f.encode())
        self.frames_tx += 1
        self.add_log(f"⇧ {f.short()}" + ("" if ok else " — порт закрыт"), "debug" if ok else "warn")

    async def _respond(self) -> None:
        frame, events = self.link.next_frame()
        for ev in events:
            self._handle_event(ev)
        if frame is None:
            if not self.cfg["answer_idle"]:
                return
            frame = Frame(FT.IDLE, src=self.my_id, dst=HOST_ID)
        await self._send_frame(frame)

    def _handle_event(self, ev: LinkEvent) -> None:
        if ev.kind == "message":
            d = ev.data
            self.upsert_message({"uid": f"in-{d['src']}-{d['msg_id']}-{time.time_ns()}", "src": d["src"],
                                 "dst": d["dst"], "text": d["text"], "dir": "in", "status": "delivered",
                                 "fragments": d["fragments"]})
        elif ev.kind in ("status", "progress"):
            msg: OutMsg = ev.data["msg"]
            uid = msg.meta.get("ui")
            if uid:
                rec = {"uid": uid, "progress": f"{len(msg.acked)}/{msg.total}"}
                # квитанция конечной доставки может прийти раньше, чем ACK хоста на последний фрагмент
                if self.messages.get(uid, {}).get("status") != "delivered":
                    rec["status"] = msg.status
                self.upsert_message(rec)
        elif ev.kind == "receipt":
            uid = self.sent_index.get((ev.data["final_dst"], ev.data["msg_id"]))
            if uid and uid in self.messages:
                self.upsert_message({"uid": uid, "status": "delivered" if ev.data["ok"] else "failed"})

    # ------------------------------------------------------------ режим push
    async def _push_loop(self) -> None:
        sf, bw, _ = RU864_DR.get(int(self.cfg["push_dr"]), RU864_DR[0])
        while True:
            frame, events = self.link.next_frame()
            for ev in events:
                self._handle_event(ev)
            if frame is None:
                self.wake.clear()
                retry = self.link.next_retry_at()
                timeout = 3600 if retry is None else max(0.05, retry - time.monotonic())
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout)
                except asyncio.TimeoutError:
                    pass
                continue
            await self.duty.acquire(airtime(len(frame.encode()) + 7, sf, bw))
            await self._send_frame(frame)
            self.push_peers()

    async def _silence_watch(self) -> None:
        limit = float(self.cfg.get("silence_warning", 300)) * self.time_scale
        started = time.time()
        warned = False
        while True:
            await asyncio.sleep(max(limit / 10, 0.5))
            last = self.last_host_contact or started
            if self.serial_ok and time.time() - last > limit:
                if not warned:
                    self.add_log(
                        f"от хоста ничего не приходило {limit:.0f} с. Проверьте: запущен ли хост и видит ли он "
                        f"этот SH-2 (диагностика: python -m loramsg.diag server), класс C и внешнее питание "
                        f"модема, проводку A/B и TXD/RXD, скорость порта ({self.serial.baudrate} 8N1). "
                        f"Счётчик ошибок CRC: {self.parser.crc_errors}", "warn")
                    warned = True
            else:
                warned = False

    async def run(self) -> None:
        w = self.cfg["web"]
        runner = await self.start_web(w["host"], int(w["port"]))
        tasks = [asyncio.create_task(self.serial.run())]
        if self.mode == "poll":
            tasks.append(asyncio.create_task(self._silence_watch()))
        if self.mode == "push":
            tasks.append(asyncio.create_task(self._push_loop()))
        try:
            await asyncio.gather(*tasks)
        finally:
            for t in tasks:
                t.cancel()
            await runner.cleanup()


def main() -> None:
    ap = argparse.ArgumentParser(description="LoRa-мессенджер: удалённый абонент")
    ap.add_argument("--config", required=True)
    ap.add_argument("--id", type=int, help="переопределить ID абонента (1..4)")
    ap.add_argument("--serial", help="переопределить порт: COM3, /dev/ttyUSB0, socket://IP:PORT")
    ap.add_argument("--baudrate", type=int)
    ap.add_argument("--web-port", type=int)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        raise SystemExit(f"[X] {exc}")
    if args.id:
        cfg["id"] = args.id
        cfg["title"] = cfg.get("peer_names", {}).get(str(args.id), f"Абонент {args.id}")
        cfg["history_file"] = None
    if args.serial:
        cfg.setdefault("serial", {})["url"] = args.serial
    if args.baudrate:
        cfg.setdefault("serial", {})["baudrate"] = args.baudrate
    if args.web_port:
        cfg.setdefault("web", {"host": "127.0.0.1"})["port"] = args.web_port
    if not report_config(*check_client_config(cfg), args.config):
        raise SystemExit(2)
    run_main(lambda: ClientApp(cfg))


if __name__ == "__main__":
    main()
