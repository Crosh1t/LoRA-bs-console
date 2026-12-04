"""Ядро: приём uplink с SH-2 НСУ → MySQL → пересылка на SH-2 концентратора."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Dict, List, Optional, Set

from .autosend import AutoSendScheduler
from .db import ChannelPair, Database
from .line_test import HopId, LineTestRun, new_run
from .service_frame import make_line_test, make_service, parse
from .vega_bridge import Sh2Reassembler, UplinkMeta, sh2_wrap_downlink, make_server_transport

log = logging.getLogger("bsconsole")


class BsConsoleApp:
    def __init__(self, cfg: dict, db: Database) -> None:
        self.cfg = cfg
        self.db = db
        self.title = cfg.get("title", "BS Console")
        self.sh2 = Sh2Reassembler()
        self.server_ok = False
        self.server_status = "подключение…"
        self.gateway_online = False
        self.gateway_id: Optional[str] = None
        self._pending_tests: Dict[str, LineTestRun] = {}
        self._test_by_channel: Dict[int, LineTestRun] = {}
        self._service_seq: Dict[int, int] = {i: 0 for i in range(1, 5)}
        self._logs: List[dict] = []
        self.autosend = AutoSendScheduler(self._autosend_one, min_interval=float(cfg.get("autosend_min_sec", 1)))
        self.transport = make_server_transport(
            cfg["server"],
            self._on_uplink,
            self._on_server_status,
            self._on_downlink_status,
        )
        self._loop_task: Optional[asyncio.Task] = None

    # ------------------------------------------------------------------ lifecycle
    async def start_background(self) -> None:
        self._loop_task = asyncio.create_task(self.transport.run())
        self._reload_autosend()

    async def stop(self) -> None:
        self.autosend.stop_all()
        if self._loop_task:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass

    def _reload_autosend(self) -> None:
        self.autosend.stop_all()
        for ch in self.db.list_channels():
            if ch.enabled and ch.autosend_sec:
                self.autosend.set_channel(ch.id, ch.autosend_sec)

    def _log(self, text: str, level: str = "info") -> None:
        entry = {"ts": time.time(), "text": text, "level": level}
        self._logs.append(entry)
        if len(self._logs) > 500:
            self._logs = self._logs[-500:]
        getattr(log, level if level != "warn" else "warning")(text)

    # ------------------------------------------------------------------ vega callbacks
    def _on_server_status(self, text: str, ok: bool) -> None:
        self.server_status = text
        self.server_ok = ok
        if ok and "авторизован" in text:
            self._log(text)

    def _on_downlink_status(self, dev_eui: str, status: str) -> None:
        if status and status != "SUCCESS":
            self._log(f"downlink {dev_eui}: {status}", "warn")

    def _on_uplink(self, dev_eui: str, payload: bytes, meta: UplinkMeta) -> None:
        asyncio.ensure_future(self._handle_uplink(dev_eui, payload, meta))

    async def _handle_uplink(self, dev_eui: str, payload: bytes, meta: UplinkMeta) -> None:
        data, note = self.sh2.feed(dev_eui.upper(), payload)
        if data is None:
            if note != "ok" and "часть" not in note:
                self._log(f"SH-2 {dev_eui}: {note}", "debug")
            return
        found = self.db.find_by_eui(dev_eui)
        if not found:
            self._log(f"uplink от неизвестного DevEUI {dev_eui}", "warn")
            return
        ch, side = found
        self.db.touch_seen(ch.id, side)
        svc, _ = parse(data)
        is_test = svc is not None and svc.frame_type == 1
        msg_id = self.db.insert_message(
            channel_id=ch.id,
            direction="nsu_in" if side == "nsu" else "service_in",
            dev_eui=dev_eui.upper(),
            payload_hex=data.hex(),
            payload_len=len(data),
            is_test=1 if is_test else 0,
            rssi=meta.rssi,
            snr=meta.snr,
            gateway_id=meta.gateway,
            fcnt=meta.fcnt,
            related_id=None,
        )
        if meta.gateway:
            self.gateway_id = meta.gateway
            self.gateway_online = True
        self._log(f"Канал {ch.id}: приём {len(data)} Б с {side} DevEUI {dev_eui[:8]}… (id={msg_id})")

        if is_test and svc:
            run = self._pending_tests.get(svc.token) or self._test_by_channel.get(ch.id)
            if run and run.channel_id == ch.id:
                run.set_hop(HopId.UPLINK_LOOP, True, f"ответ {len(data)} Б")
                run.finished_ms = int(time.time() * 1000)
                self.db.save_line_test(run.summary())
                self._pending_tests.pop(svc.token, None)
                self._test_by_channel.pop(ch.id, None)
            return

        if side == "nsu" and ch.enabled:
            run = self._test_by_channel.get(ch.id)
            if run:
                run.set_hop(HopId.DB_STORE, True, f"msg_id={msg_id}")
            await self._forward_to_conc(ch, data, msg_id, run)

    async def _forward_to_conc(self, ch: ChannelPair, data: bytes, related_id: int,
                               run: Optional[LineTestRun]) -> None:
        wrapped = sh2_wrap_downlink(data)
        ok = await self.transport.send(ch.conc_dev_eui, wrapped)
        self.db.insert_message(
            channel_id=ch.id,
            direction="conc_out",
            dev_eui=ch.conc_dev_eui,
            payload_hex=wrapped.hex(),
            payload_len=len(wrapped),
            is_test=0,
            rssi=None,
            snr=None,
            gateway_id=self.gateway_id,
            fcnt=None,
            related_id=related_id,
        )
        detail = "успех" if ok else (self.transport.last_error or "ошибка")
        if run:
            run.set_hop(HopId.FORWARD, ok, detail)
            if not run.finished_ms:
                run.finished_ms = int(time.time() * 1000)
            self.db.save_line_test(run.summary())
            self._test_by_channel.pop(ch.id, None)
        self._log(f"Канал {ch.id}: пересылка на концентратор — {detail}", "info" if ok else "warn")

    # ------------------------------------------------------------------ API
    def snapshot(self) -> dict:
        return {
            "title": self.title,
            "server_ok": self.server_ok,
            "server_status": self.server_status,
            "gateway_online": self.gateway_online,
            "gateway_id": self.gateway_id,
            "channels": [c.to_dict() for c in self.db.list_channels()],
            "messages": self.db.recent_messages(limit=80),
            "line_tests": self.db.recent_line_tests(limit=15),
            "logs": self._logs[-100:],
        }

    def update_channel(self, data: dict) -> ChannelPair:
        ch = self.db.upsert_channel(data)
        self._reload_autosend()
        return ch

    async def run_line_test(self, channel_id: int) -> dict:
        ch = self.db.get_channel(channel_id)
        if not ch or not ch.enabled:
            raise ValueError("канал не найден или выключен")
        run = new_run(channel_id)
        self._test_by_channel[channel_id] = run
        self._pending_tests[run.token] = run

        run.set_hop(HopId.VEGA_WS, self.server_ok and self.transport.connected.is_set(), self.server_status)
        run.set_hop(HopId.GATEWAY, self.gateway_online, self.gateway_id or "нет uplink от БС")
        nsu_recent = self._recent(ch.last_nsu_seen)
        conc_recent = self._recent(ch.last_conc_seen)
        run.set_hop(HopId.NSU_SH2, nsu_recent, ch.last_nsu_seen or "нет приёма")
        run.set_hop(HopId.CONC_SH2, conc_recent, ch.last_conc_seen or "нет приёма")

        frame = make_line_test(channel_id, 0, run.token)
        wrapped = sh2_wrap_downlink(frame)
        ok = await self.transport.send(ch.conc_dev_eui, wrapped)
        run.set_hop(HopId.DOWNLINK, ok, self.transport.last_error if not ok else f"{len(frame)} Б")
        self.db.insert_message(
            channel_id=channel_id,
            direction="service_out",
            dev_eui=ch.conc_dev_eui,
            payload_hex=wrapped.hex(),
            payload_len=len(wrapped),
            is_test=1,
            rssi=None,
            snr=None,
            gateway_id=self.gateway_id,
            fcnt=None,
            related_id=None,
        )
        if not ok:
            run.finished_ms = int(time.time() * 1000)
            self.db.save_line_test(run.summary())
            self._test_by_channel.pop(channel_id, None)
            self._pending_tests.pop(run.token, None)
        else:
            asyncio.ensure_future(self._line_test_timeout(run.token, channel_id))
        return run.summary()

    async def _line_test_timeout(self, token: str, channel_id: int) -> None:
        await asyncio.sleep(float(self.cfg.get("line_test_timeout_sec", 45)))
        run = self._pending_tests.get(token)
        if not run:
            return
        if HopId.UPLINK_LOOP not in run.hops:
            run.set_hop(HopId.UPLINK_LOOP, False, "таймаут ответа по цепочке (нужен эхо-контур RS-232 на НСУ)")
        run.finished_ms = int(time.time() * 1000)
        self.db.save_line_test(run.summary())
        self._pending_tests.pop(token, None)
        self._test_by_channel.pop(channel_id, None)

    async def _autosend_one(self, channel_id: int) -> bool:
        ch = self.db.get_channel(channel_id)
        if not ch or not ch.enabled:
            return False
        self._service_seq[channel_id] = (self._service_seq[channel_id] + 1) % 0xFFFFFFFF
        frame = make_service(channel_id, self._service_seq[channel_id])
        wrapped = sh2_wrap_downlink(frame)
        ok = await self.transport.send(ch.conc_dev_eui, wrapped)
        self.db.insert_message(
            channel_id=channel_id,
            direction="service_out",
            dev_eui=ch.conc_dev_eui,
            payload_hex=wrapped.hex(),
            payload_len=len(wrapped),
            is_test=1,
            rssi=None,
            snr=None,
            gateway_id=self.gateway_id,
            fcnt=None,
            related_id=None,
        )
        self._log(f"Автоотправка канал {channel_id}: {'OK' if ok else 'FAIL'}", "debug")
        return ok

    @staticmethod
    def _recent(ts: Optional[str], window_sec: float = 300) -> bool:
        if not ts:
            return False
        try:
            from datetime import datetime
            dt = datetime.fromisoformat(ts.replace(" ", "T"))
            return (time.time() - dt.timestamp()) < window_sec
        except ValueError:
            return False