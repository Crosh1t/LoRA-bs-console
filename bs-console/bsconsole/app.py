"""Ядро: двунаправленный мост НСУ ↔ MySQL ↔ концентратор через SH-2 и Vega Server."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Dict, List, Optional

from .autosend import AutoSendScheduler
from .db import ChannelPair, Database
from .line_test import HopId, LineTestMode, LineTestRun, new_run, parse_line_test_mode
from .service_frame import TYPE_LINE_TEST, make_line_test, make_service, new_test_token, parse
from .vega_bridge import Sh2Reassembler, UplinkMeta, sh2_wrap_downlink, make_server_transport

log = logging.getLogger("bsconsole")

DIR_LABELS = {
    "nsu_in": "приём НСУ",
    "conc_out": "→ концентратор",
    "conc_in": "приём конц.",
    "nsu_out": "→ НСУ",
    "service_in": "служебный приём",
    "service_out": "служебная отпр.",
}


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
        self._service_seq: int = 0
        self._autosend_leg: Dict[int, str] = {}
        self._logs: List[dict] = []
        self.bench_mode = bool(cfg.get("bench_mode", False))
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
        await self._stop_transport()

    async def _stop_transport(self) -> None:
        if self._loop_task:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
            self._loop_task = None

    async def reload_transport(self, server_cfg: dict) -> None:
        await self._stop_transport()
        self.cfg["server"] = server_cfg
        self.transport = make_server_transport(
            server_cfg,
            self._on_uplink,
            self._on_server_status,
            self._on_downlink_status,
        )
        self._loop_task = asyncio.create_task(self.transport.run())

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
        is_bc = svc is not None
        is_test = is_bc and svc.frame_type == TYPE_LINE_TEST
        if side == "nsu":
            direction = "nsu_in"
        elif is_bc:
            direction = "service_in"
        else:
            direction = "conc_in"

        run = self._test_by_channel.get(ch.id)
        msg_id = self.db.insert_message(
            channel_id=ch.id,
            direction=direction,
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
        dir_ru = DIR_LABELS.get(direction, direction)
        self._log(f"Канал {ch.id}: {dir_ru}, {len(data)} Б с {side} DevEUI {dev_eui[:8]}… (id={msg_id})")

        if is_test and svc:
            self._on_line_test_uplink(ch, side, svc, data, run)
            return

        if side == "nsu" and ch.enabled:
            if run and run.mode in (LineTestMode.FORWARD, LineTestMode.BOTH):
                run.set_hop(HopId.DB_STORE, True, f"msg_id={msg_id}")
            await self._forward_to_conc(ch, data, msg_id, run)

        if side == "conc" and ch.enabled and not is_bc:
            if run and run.mode in (LineTestMode.REVERSE, LineTestMode.BOTH):
                run.set_hop(HopId.CONC_IN, True, f"msg_id={msg_id}")
            await self._forward_to_nsu(ch, data, msg_id, run)

    def _on_line_test_uplink(self, ch: ChannelPair, side: str, svc, data: bytes,
                             run: Optional[LineTestRun]) -> None:
        if not run or run.channel_id != ch.id:
            return
        if svc.token != run.token:
            return
        bench = run.bench_mode
        if run.mode in (LineTestMode.FORWARD, LineTestMode.BOTH):
            if run._pending_leg not in (None, "forward"):
                pass
            elif side == "nsu" or (bench and side == "conc"):
                who = "конц." if side == "conc" else "НСУ"
                run.set_hop(HopId.UPLINK_LOOP, True, f"эхо {len(data)} Б со стороны {who}")
                self._finish_line_test_leg(run, ch)
                return
        if run.mode in (LineTestMode.REVERSE, LineTestMode.BOTH):
            if run.mode == LineTestMode.BOTH and run._pending_leg == "forward":
                return
            if side == "conc" or (bench and side == "nsu"):
                who = "НСУ" if side == "nsu" else "конц."
                run.set_hop(HopId.UPLINK_LOOP_REV, True, f"эхо {len(data)} Б со стороны {who}")
                self._finish_line_test_leg(run, ch)

    def _finish_line_test_leg(self, run: LineTestRun, ch: ChannelPair) -> None:
        if run.mode == LineTestMode.BOTH and run._pending_leg == "forward":
            old_token = run.token
            run._pending_leg = "reverse"
            run.token = new_test_token()
            self._pending_tests.pop(old_token, None)
            self._pending_tests[run.token] = run
            asyncio.ensure_future(self._start_reverse_leg(run, ch))
            return
        run.finished_ms = int(time.time() * 1000)
        self.db.save_line_test(run.summary())
        self._pending_tests.pop(run.token, None)
        self._test_by_channel.pop(ch.id, None)

    async def _start_reverse_leg(self, run: LineTestRun, ch: ChannelPair) -> None:
        frame = make_line_test(ch.id, 0, run.token)
        wrapped = sh2_wrap_downlink(frame)
        ok = await self.transport.send(ch.nsu_dev_eui, wrapped)
        run.set_hop(HopId.DOWNLINK_NSU, ok, self.transport.last_error if not ok else f"{len(frame)} Б")
        self.db.insert_message(
            channel_id=ch.id,
            direction="nsu_out",
            dev_eui=ch.nsu_dev_eui,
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
            self._pending_tests.pop(run.token, None)
            self._test_by_channel.pop(ch.id, None)
        else:
            asyncio.ensure_future(self._line_test_timeout(run.token, ch.id))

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
        if run and run.mode in (LineTestMode.FORWARD, LineTestMode.BOTH):
            run.set_hop(HopId.FORWARD, ok, detail)
        self._log(f"Канал {ch.id}: пересылка на концентратор — {detail}", "info" if ok else "warn")

    async def _forward_to_nsu(self, ch: ChannelPair, data: bytes, related_id: int,
                              run: Optional[LineTestRun]) -> None:
        wrapped = sh2_wrap_downlink(data)
        ok = await self.transport.send(ch.nsu_dev_eui, wrapped)
        self.db.insert_message(
            channel_id=ch.id,
            direction="nsu_out",
            dev_eui=ch.nsu_dev_eui,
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
        if run and run.mode in (LineTestMode.REVERSE, LineTestMode.BOTH):
            run.set_hop(HopId.FORWARD_NSU, ok, detail)
        self._log(f"Канал {ch.id}: пересылка на НСУ — {detail}", "info" if ok else "warn")

    # ------------------------------------------------------------------ API
    def snapshot(self, *, setup_required: bool = False, settings: Optional[dict] = None) -> dict:
        msgs = self.db.recent_messages(limit=80)
        for m in msgs:
            m["direction_label"] = DIR_LABELS.get(m.get("direction", ""), m.get("direction"))
        out = {
            "title": self.title,
            "bench_mode": self.bench_mode,
            "server_ok": self.server_ok,
            "server_status": self.server_status,
            "gateway_online": self.gateway_online,
            "gateway_id": self.gateway_id,
            "channels": [c.to_dict() for c in self.db.list_channels()],
            "messages": msgs,
            "line_tests": self.db.recent_line_tests(limit=15),
            "logs": self._logs[-100:],
            "direction_labels": DIR_LABELS,
            "setup_required": setup_required,
        }
        if settings is not None:
            out["settings"] = settings
        return out

    def update_channel(self, data: dict) -> ChannelPair:
        ch = self.db.upsert_channel(data)
        self._reload_autosend()
        return ch

    async def run_line_test(self, channel_id: int, mode: Optional[str] = None) -> dict:
        test_mode = parse_line_test_mode(mode)
        ch = self.db.get_channel(channel_id)
        if not ch or not ch.enabled:
            raise ValueError("канал не найден или выключен")
        run = new_run(channel_id, test_mode, bench_mode=self.bench_mode)
        if test_mode == LineTestMode.BOTH:
            run._pending_leg = "forward"
        self._test_by_channel[channel_id] = run
        self._pending_tests[run.token] = run

        run.set_hop(HopId.VEGA_WS, self.server_ok and self.transport.connected.is_set(), self.server_status)
        run.set_hop(HopId.GATEWAY, self.gateway_online, self.gateway_id or "нет uplink от БС")
        nsu_recent = self._recent(ch.last_nsu_seen)
        conc_recent = self._recent(ch.last_conc_seen)
        run.set_hop(HopId.NSU_SH2, nsu_recent, ch.last_nsu_seen or "нет приёма")
        run.set_hop(HopId.CONC_SH2, conc_recent, ch.last_conc_seen or "нет приёма")

        if test_mode in (LineTestMode.FORWARD, LineTestMode.BOTH):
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
        elif test_mode == LineTestMode.REVERSE:
            frame = make_line_test(channel_id, 0, run.token)
            wrapped = sh2_wrap_downlink(frame)
            ok = await self.transport.send(ch.nsu_dev_eui, wrapped)
            run.set_hop(HopId.DOWNLINK_NSU, ok, self.transport.last_error if not ok else f"{len(frame)} Б")
            self.db.insert_message(
                channel_id=channel_id,
                direction="nsu_out",
                dev_eui=ch.nsu_dev_eui,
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
        if run.mode in (LineTestMode.FORWARD, LineTestMode.BOTH):
            if run._pending_leg in (None, "forward") and HopId.UPLINK_LOOP not in run.hops:
                hint = (
                    "таймаут: на стенде запустите bench_endpoint line_test_helper на ПК концентратора"
                    if run.bench_mode
                    else "таймаут: нужен эхо-контур RS-232 на НСУ (прямой круг)"
                )
                run.set_hop(HopId.UPLINK_LOOP, False, hint)
                if run.mode == LineTestMode.FORWARD:
                    run.finished_ms = int(time.time() * 1000)
                    self.db.save_line_test(run.summary())
                    self._pending_tests.pop(token, None)
                    self._test_by_channel.pop(channel_id, None)
                    return
                ch = self.db.get_channel(channel_id)
                if ch:
                    self._finish_line_test_leg(run, ch)
                    return
        if run.mode in (LineTestMode.REVERSE, LineTestMode.BOTH):
            if HopId.UPLINK_LOOP_REV not in run.hops:
                hint = (
                    "таймаут: на стенде запустите bench_endpoint line_test_helper на ПК НСУ"
                    if run.bench_mode
                    else "таймаут: нужен эхо-контур RS-232 на концентраторе (обратный круг)"
                )
                run.set_hop(HopId.UPLINK_LOOP_REV, False, hint)
        run.finished_ms = int(time.time() * 1000)
        self.db.save_line_test(run.summary())
        self._pending_tests.pop(token, None)
        self._test_by_channel.pop(channel_id, None)

    async def _autosend_one(self, channel_id: int) -> bool:
        ch = self.db.get_channel(channel_id)
        if not ch or not ch.enabled:
            return False
        target = ch.autosend_target or "conc"
        if target == "both":
            leg = self._autosend_leg.get(channel_id, "conc")
            send_conc = leg == "conc"
            self._autosend_leg[channel_id] = "nsu" if send_conc else "conc"
        else:
            send_conc = target == "conc"
        self._service_seq = (self._service_seq + 1) % 0xFFFFFFFF
        frame = make_service(channel_id, self._service_seq)
        wrapped = sh2_wrap_downlink(frame)
        dev = ch.conc_dev_eui if send_conc else ch.nsu_dev_eui
        ok = await self.transport.send(dev, wrapped)
        direction = "service_out" if send_conc else "nsu_out"
        self.db.insert_message(
            channel_id=channel_id,
            direction=direction,
            dev_eui=dev,
            payload_hex=wrapped.hex(),
            payload_len=len(wrapped),
            is_test=1,
            rssi=None,
            snr=None,
            gateway_id=self.gateway_id,
            fcnt=None,
            related_id=None,
        )
        dest = "конц." if send_conc else "НСУ"
        self._log(f"Автоотправка канал {channel_id} → {dest}: {'OK' if ok else 'FAIL'}", "debug")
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