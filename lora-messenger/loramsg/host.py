"""Хост-приложение: работает с сетевым сервером LoRaWAN, опрашивает до 4 абонентов,
ретранслирует сообщения между ними и показывает веб-интерфейс чата.

Запуск:  python -m loramsg.host --config configs/host.json
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .checks import ConfigError, check_host_config, load_config, normalize_eui, report_config, run_main
from .lora import DutyCycle, airtime, dr_from_sf, parse_dr_string
from .protocol import (BROADCAST, CLIENT_IDS, FRAME_OVERHEAD, FT, HOST_ID, Frame, FrameParser,
                       Sh2Reassembler, max_message_bytes, sh2_wrap_downlink)
from .session import Link, LinkEvent, OutMsg
from .transports import UplinkMeta, make_server_transport
from .webui import ChatCore

DEFAULTS = {
    "web": {"host": "127.0.0.1", "port": 8080},
    "mode": "poll",               # poll — хост опрашивает абонентов; push — абоненты передают сами
    "mtu_down": 48,               # байт кадра в одном downlink (без 1 байта типа SH-2)
    "mtu_up": 39,                 # байт кадра в одном uplink (SH-2 кладёт до 39 байт в пакет 0x0D)
    "response_timeout": "auto",   # ожидание ответа на downlink, с; auto = эфир вниз + эфир вверх + margin
    "response_margin": 8.0,       # запас на задержки сервера/БС/модема, с
    "retry_timeout": "auto",      # повтор фрагмента без ACK (push); в poll — сразу после таймаута ответа
    "poll_interval": 60.0,        # опрос «молчащего» абонента, с
    "offline_after_misses": 3,
    "max_sends": 8,               # попыток на фрагмент (в среднем), затем сообщение помечается «не доставлено»
    "gateway_duty": 0.10,         # дьюти-цикл БС на 869,1 МГц (RX2), доля
    "device_duty": 0.10,          # дьюти-цикл абонента (868,9/869,1 МГц)
    "rx2_dr": 0,                  # DR второго окна (класс C передаёт в RX2) — для оценки эфира
    "default_up_dr": 0,
    "time_scale": 1.0,            # <1 только для симулятора
    "history_file": None,
}

DOWNLINK_HINTS = {
    "PAYLOAD_SIZE_ERR": "кадр не помещается при текущем RX2 DR, уменьшите mtu_down",
    "NO_VACANT_GW": "нет свободной БС: БС не в сети или занята передачей",
    "POWER_ERR": "мощность БС в Vega Server не входит в tx_lut global_conf.json",
    "FREQ_ERR": "частота не поддерживается БС — проверьте частотный план RU868",
    "LATENCY_ERR": "слишком большая задержка связи сервер–БС",
    "COLLISION_ERR": "коллизия: устройство зарегистрировано как CLASS_A?",
    "TOO_LARGE_GW_PING_ERR": "слишком большой пинг до БС",
}


@dataclass
class ClientState:
    cid: int
    dev_eui: str
    name: str
    link: Link
    duty: DutyCycle
    parser: FrameParser = field(default_factory=FrameParser)
    online: bool = False
    last_seen: Optional[float] = None
    rssi: Optional[float] = None
    snr: Optional[float] = None
    dr: Optional[str] = None
    up_dr: int = 0
    misses: int = 0
    next_poll: float = 0.0
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    response: asyncio.Event = field(default_factory=asyncio.Event)
    uplinks: int = 0
    downlinks: int = 0


class HostApp(ChatCore):
    role = "host"

    def __init__(self, cfg: dict) -> None:
        self.cfg = {**DEFAULTS, **cfg}
        super().__init__(self.cfg.get("title", "Хост"), self.cfg.get("history_file"))
        c = self.cfg
        self.mode = c["mode"]
        self.time_scale = float(c["time_scale"])
        self.sh2 = Sh2Reassembler()
        if c["retry_timeout"] != "auto":
            retry = float(c["retry_timeout"])
        elif self.mode == "poll":
            retry = 0.0
        else:
            toa = airtime(int(c["mtu_down"]) + 1, *_sf_bw(int(c["rx2_dr"]))) + \
                airtime(int(c["mtu_up"]) + 7, *_sf_bw(int(c["default_up_dr"])))
            retry = self._response_timeout(toa, 0.0) * 2
        self.gw_duty = DutyCycle(float(c["gateway_duty"]), self.time_scale)
        self.gw_lock = asyncio.Lock()
        self.clients: Dict[int, ClientState] = {}
        self.by_eui: Dict[str, ClientState] = {}
        for item in c["clients"]:
            cid = int(item["id"])
            if cid not in CLIENT_IDS:
                raise ValueError(f"id абонента должен быть 1..4, получено {cid}")
            eui = normalize_eui(item["dev_eui"])
            link = Link(HOST_ID, cid, int(c["mtu_down"]), retry_timeout=retry,
                        max_sends=int(c["max_sends"]))
            st = ClientState(cid, eui, item.get("name", f"Абонент {cid}"), link,
                             DutyCycle(float(c["device_duty"]), self.time_scale), up_dr=int(c["default_up_dr"]))
            self.clients[cid] = st
            self.by_eui[eui] = st
        self.server_ok = False
        self.server_status = "подключение…"
        self.unknown_euis: set = set()
        self.transport = make_server_transport(c["server"], self.on_uplink, self.on_server_status,
                                               self.on_downlink_status)

    # ------------------------------------------------------------ UI
    def info(self) -> dict:
        return {"id": HOST_ID, "mode": self.mode, "server": self.transport.name,
                "server_ok": self.server_ok, "server_status": self.server_status,
                "max_message_bytes": max_message_bytes(int(self.cfg["mtu_down"])),
                "chunk": int(self.cfg["mtu_down"]) - FRAME_OVERHEAD,
                "gateway_wait": round(self.gw_duty.wait_time(), 1)}

    def peers(self) -> List[dict]:
        out = [{"id": BROADCAST, "name": "Все абоненты", "online": True}]
        for st in self.clients.values():
            out.append({"id": st.cid, "name": st.name, "dev_eui": st.dev_eui, "online": st.online,
                        "last_seen": st.last_seen, "rssi": st.rssi, "snr": st.snr, "dr": st.dr,
                        "queue": len(st.link.out), "uplinks": st.uplinks, "downlinks": st.downlinks})
        return out

    def name_of(self, nid: int) -> str:
        if nid == HOST_ID:
            return "Хост"
        if nid == BROADCAST:
            return "Все"
        st = self.clients.get(nid)
        return st.name if st else f"#{nid}"

    def send_text(self, dst: int, text: str) -> dict:
        text = text.strip()
        if not text:
            raise ValueError("пустое сообщение")
        targets = list(self.clients) if dst == BROADCAST else [dst]
        for t in targets:
            if t not in self.clients:
                raise ValueError(f"нет абонента {t}")
        rec = {"uid": f"h{time.time_ns()}", "src": HOST_ID, "dst": dst, "text": text, "dir": "out",
               "status": "queued", "targets": {str(t): "queued" for t in targets}}
        for t in targets:
            st = self.clients[t]
            msg = st.link.enqueue(text, HOST_ID, dst, meta={"ui": rec["uid"], "target": t})
            rec["fragments"] = msg.total
            st.wake.set()
        self.upsert_message(rec)
        self.push_peers()
        return rec

    # ------------------------------------------------------------ сервер
    def on_server_status(self, text: str, ok: bool) -> None:
        self.server_ok, self.server_status = ok, text
        self.add_log(f"{self.transport.name}: {text}", "info" if ok else "warn")
        self.push_peers()

    def on_downlink_status(self, dev_eui: str, status: str) -> None:
        st = self.by_eui.get(dev_eui.upper())
        hint = DOWNLINK_HINTS.get(status, "")
        self.add_log(f"downlink на {st.name if st else dev_eui} не ушёл в эфир: {status}"
                     + (f" — {hint}" if hint else ""), "warn")

    def on_uplink(self, dev_eui: str, payload: bytes, meta: UplinkMeta) -> None:
        st = self.by_eui.get(dev_eui)
        if st is None:
            if dev_eui not in self.unknown_euis:
                self.unknown_euis.add(dev_eui)
                self.add_log(f"uplink от устройства {dev_eui}, которого нет в clients[] конфига хоста — "
                             f"если это SH-2 абонента, впишите этот DevEUI в host.json", "warn")
            return
        st.uplinks += 1
        st.rssi, st.snr, st.dr = meta.rssi, meta.snr, meta.dr
        sfbw = parse_dr_string(meta.dr)
        if sfbw:
            st.up_dr = dr_from_sf(*sfbw)
        data, note = self.sh2.feed(dev_eui, payload)
        if data is None:
            if note != "ok" and not note.startswith("часть"):
                self.add_log(f"{st.name}: {note}")
            return
        for f in st.parser.feed(data):
            if f.src != st.cid:
                self.add_log(f"{st.name}: кадр с чужим адресом src={f.src} отброшен", "warn")
                continue
            self._on_frame(st, f)

    def _on_frame(self, st: ClientState, f: Frame) -> None:
        was_online = st.online
        st.online, st.last_seen, st.misses = True, time.time(), 0
        if not was_online:
            self.add_log(f"{st.name} в сети (RSSI {st.rssi}, SNR {st.snr}, {st.dr})")
        self.add_log(f"⇧ {st.name}: {f.short()}", "debug")
        for ev in st.link.on_frame(f):
            self._handle_event(st, ev)
        if f.more or st.link.has_pending():
            st.next_poll = 0.0
        st.response.set()
        st.wake.set()
        self.push_peers()

    def _handle_event(self, st: ClientState, ev: LinkEvent) -> None:
        if ev.kind == "message":
            self._on_message(st, ev.data)
        elif ev.kind in ("status", "progress"):
            self._on_status(st, ev.data["msg"])

    def _on_message(self, st: ClientState, d: dict) -> None:
        src, dst, text = d["src"], d["dst"], d["text"]
        uid = f"in{st.cid}-{d['msg_id']}-{time.time_ns()}"
        if dst == HOST_ID:
            self.upsert_message({"uid": uid, "src": src, "dst": dst, "text": text, "dir": "in",
                                 "status": "delivered", "fragments": d["fragments"], "rssi": st.rssi})
            return
        targets = [c for c in self.clients if c != src] if dst == BROADCAST else [dst]
        rec = {"uid": uid, "src": src, "dst": dst, "text": text,
               "dir": "in" if dst == BROADCAST else "transit", "status": "relaying",
               "fragments": d["fragments"], "targets": {str(t): "queued" for t in targets}}
        if dst != BROADCAST and dst not in self.clients:
            rec["status"] = "failed"
            st.link.enqueue_receipt(dst, src, d["msg_id"], False)
        for t in targets:
            if t not in self.clients:
                continue
            self.clients[t].link.enqueue(text, src, dst, meta={"ui": uid, "target": t, "origin": src,
                                                                "orig_id": d["msg_id"]})
            self.clients[t].wake.set()
        self.add_log(f"ретрансляция {self.name_of(src)} → {self.name_of(dst)} ({d['bytes']} Б)")
        self.upsert_message(rec)

    def _on_status(self, st: ClientState, msg: OutMsg) -> None:
        uid = msg.meta.get("ui")
        rec = self.messages.get(uid) if uid else None
        if rec is None:
            return
        targets = dict(rec.get("targets", {}))
        if msg.status in ("delivered", "sent", "failed", "sending"):
            targets[str(msg.meta["target"])] = "delivered" if msg.status == "sent" else msg.status
        progress = f"{len(msg.acked)}/{msg.total}"
        vals = list(targets.values())
        if all(v == "delivered" for v in vals):
            status = "delivered"
        elif all(v in ("delivered", "failed") for v in vals):
            status = "failed" if all(v == "failed" for v in vals) else "partial"
        else:
            status = "sending" if rec.get("dir") != "transit" else "relaying"
        self.upsert_message({"uid": uid, "targets": targets, "status": status, "progress": progress})
        origin = msg.meta.get("origin")
        if origin is not None and msg.dst != BROADCAST and msg.status in ("delivered", "failed"):
            o = self.clients.get(origin)
            if o:
                o.link.enqueue_receipt(msg.dst, origin, msg.meta["orig_id"], msg.status == "delivered")
                o.wake.set()

    # ------------------------------------------------------------ планировщик
    async def _downlink(self, st: ClientState, f: Frame):
        payload = sh2_wrap_downlink(f.encode())
        sf_bw = {0: (12, 125_000), 1: (11, 125_000), 2: (10, 125_000), 3: (9, 125_000),
                 4: (8, 125_000), 5: (7, 125_000), 6: (7, 250_000)}[int(self.cfg["rx2_dr"])]
        toa = airtime(len(payload), *sf_bw)
        async with self.gw_lock:
            waited = await self.gw_duty.acquire(toa)
            if waited > 0.5:
                self.add_log(f"дьюти-цикл БС: ожидание {waited:.1f} с")
            ok = await self.transport.send(st.dev_eui, payload)
        st.downlinks += 1
        reason = getattr(self.transport, "last_error", "")
        self.add_log(f"⇩ {st.name}: {f.short()} эфир≈{toa * 1000:.0f} мс" +
                     ("" if ok else f" — ОТКЛОНЕНО{': ' + reason if reason else ''}"),
                     "debug" if ok else "warn")
        return ok, toa

    async def _client_loop(self, st: ClientState) -> None:
        await self.transport.connected.wait()
        st.next_poll = 0.0
        while True:
            if not self.transport.connected.is_set():
                await self.transport.connected.wait()
            now = time.monotonic()
            frame, events = st.link.next_frame(now)
            for ev in events:
                self._handle_event(st, ev)
            if frame is None:
                poll_due = self.mode == "poll" and now >= st.next_poll
                if poll_due:
                    frame = Frame(FT.POLL, src=HOST_ID, dst=st.cid)
                else:
                    deadline = st.next_poll if self.mode == "poll" else now + 3600
                    retry = st.link.next_retry_at()
                    if retry is not None:
                        deadline = min(deadline, retry)
                    st.wake.clear()
                    try:
                        await asyncio.wait_for(st.wake.wait(), max(0.05, deadline - time.monotonic()))
                    except asyncio.TimeoutError:
                        pass
                    continue
            toa_up = airtime(int(self.cfg["mtu_up"]) + 7, *_sf_bw(st.up_dr))
            if self.mode == "poll":
                # ответ абонента тоже займёт эфир — соблюдаем его дьюти-цикл заранее
                await st.duty.acquire(toa_up)
            st.response.clear()
            ok, toa_down = await self._downlink(st, frame)
            self.push_peers()
            if not ok:
                await asyncio.sleep(max(2 * self.time_scale, 0.2))
                continue
            if self.mode != "poll":
                continue
            try:
                await asyncio.wait_for(st.response.wait(), self._response_timeout(toa_down, toa_up))
                if not st.link.peer_more and not st.link.has_pending():
                    st.next_poll = time.monotonic() + float(self.cfg["poll_interval"])
            except asyncio.TimeoutError:
                st.misses += 1
                if st.misses >= int(self.cfg["offline_after_misses"]) and st.online:
                    st.online = False
                    self.add_log(f"{st.name}: нет ответа {st.misses} раз подряд — не в сети", "warn")
                if st.link.peer_more or st.misses < int(self.cfg["offline_after_misses"]):
                    st.next_poll = time.monotonic()
                else:
                    backoff = min(st.misses, 4)
                    st.next_poll = time.monotonic() + float(self.cfg["poll_interval"]) * backoff / 2
                self.push_peers()

    def _response_timeout(self, toa_down: float, toa_up: float) -> float:
        rt = self.cfg["response_timeout"]
        if rt != "auto":
            return float(rt)
        margin = max(float(self.cfg["response_margin"]) * self.time_scale, min(1.0, float(self.cfg["response_margin"])))
        return (toa_down + toa_up) * self.time_scale + margin

    async def run(self) -> None:
        web_cfg = self.cfg["web"]
        runner = await self.start_web(web_cfg["host"], int(web_cfg["port"]))
        tasks = [asyncio.create_task(self.transport.run())]
        tasks += [asyncio.create_task(self._client_loop(st)) for st in self.clients.values()]
        try:
            await asyncio.gather(*tasks)
        finally:
            for t in tasks:
                t.cancel()
            await runner.cleanup()


def _sf_bw(dr: int):
    from .lora import RU864_DR

    sf, bw, _ = RU864_DR.get(dr, RU864_DR[0])
    return sf, bw


def main() -> None:
    ap = argparse.ArgumentParser(description="LoRa-мессенджер: хост")
    ap.add_argument("--config", required=True)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        raise SystemExit(f"[X] {exc}")
    if not report_config(*check_host_config(cfg), args.config):
        raise SystemExit(2)
    run_main(lambda: HostApp(cfg))


if __name__ == "__main__":
    main()
