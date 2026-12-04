"""Общая часть хоста и абонента: история сообщений и веб-интерфейс (aiohttp + WebSocket)."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from pathlib import Path
from typing import Callable, Deque, Dict, List, Optional, Set

from aiohttp import WSMsgType, web

from .checks import ConfigError, explain_bind_error

log = logging.getLogger("loramsg.ui")
STATIC = Path(__file__).parent / "static"


class ChatCore:
    """История и рассылка событий в браузер. Наследники реализуют send_text() и peers()."""

    role = "?"
    on_reconfigure: Optional[Callable[[], None]] = None

    def __init__(self, title: str, history_file: Optional[str] = None) -> None:
        self.title = title
        self.messages: Dict[str, dict] = {}
        self.order: List[str] = []
        self.logs: Deque[dict] = deque(maxlen=1000)
        self._sockets: Set[web.WebSocketResponse] = set()
        self.history_file = Path(history_file) if history_file else None
        self._load_history()

    # ------------------------------------------------------------ история
    def _load_history(self) -> None:
        if not self.history_file or not self.history_file.exists():
            return
        for line in self.history_file.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec["uid"] not in self.messages:
                self.order.append(rec["uid"])
            self.messages[rec["uid"]] = rec

    def _persist(self, rec: dict) -> None:
        if self.history_file:
            with self.history_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def upsert_message(self, rec: dict) -> dict:
        uid = rec["uid"]
        if uid in self.messages:
            self.messages[uid].update(rec)
        else:
            rec.setdefault("ts", time.time())
            self.messages[uid] = rec
            self.order.append(uid)
        full = self.messages[uid]
        self._persist(full)
        self.emit({"event": "message", "message": full})
        return full

    def add_log(self, text: str, level: str = "info") -> None:
        entry = {"ts": time.time(), "text": text, "level": level}
        self.logs.append(entry)
        getattr(log, {"warn": "warning", "debug": "debug"}.get(level, "info"))("[%s] %s", self.title, text)
        self.emit({"event": "log", "log": entry})

    def emit(self, obj: dict) -> None:
        if not self._sockets:
            return
        data = json.dumps(obj, ensure_ascii=False)
        for ws in list(self._sockets):
            if ws.closed:
                self._sockets.discard(ws)
                continue
            asyncio.ensure_future(ws.send_str(data))

    # ------------------------------------------------------------ для наследников
    def peers(self) -> List[dict]:
        raise NotImplementedError

    def info(self) -> dict:
        return {}

    def send_text(self, dst: int, text: str) -> dict:
        raise NotImplementedError

    def snapshot(self) -> dict:
        return {"event": "snapshot", "role": self.role, "title": self.title, "info": self.info(),
                "peers": self.peers(), "messages": [self.messages[u] for u in self.order[-500:]],
                "logs": list(self.logs)[-200:], "can_reconfigure": self.on_reconfigure is not None}

    def push_peers(self) -> None:
        self.emit({"event": "peers", "peers": self.peers(), "info": self.info()})

    # ------------------------------------------------------------ веб-сервер
    async def _index(self, request: web.Request) -> web.Response:
        return web.FileResponse(STATIC / "index.html")

    async def _ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        self._sockets.add(ws)
        await ws.send_str(json.dumps(self.snapshot(), ensure_ascii=False))
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    req = json.loads(msg.data)
                except ValueError:
                    continue
                if req.get("action") == "send":
                    try:
                        self.send_text(int(req["dst"]), str(req.get("text", "")))
                    except (ValueError, KeyError) as exc:
                        await ws.send_str(json.dumps({"event": "error", "text": str(exc)}, ensure_ascii=False))
        finally:
            self._sockets.discard(ws)
        return ws

    async def _api_state(self, request: web.Request) -> web.Response:
        return web.json_response(self.snapshot(), dumps=lambda o: json.dumps(o, ensure_ascii=False))

    async def _api_send(self, request: web.Request) -> web.Response:
        body = await request.json()
        try:
            rec = self.send_text(int(body["dst"]), str(body.get("text", "")))
        except (ValueError, KeyError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "message": rec})

    async def _api_reconfigure(self, request: web.Request) -> web.Response:
        if self.on_reconfigure is None:
            return web.json_response({"ok": False, "error": "запущено без стартовой страницы (run-host/run-client)"},
                                     status=400)
        asyncio.get_running_loop().call_later(0.3, self.on_reconfigure)
        return web.json_response({"ok": True})

    async def start_web(self, host: str, port: int) -> web.AppRunner:
        app = web.Application()
        app.router.add_get("/", self._index)
        app.router.add_post("/api/reconfigure", self._api_reconfigure)
        app.router.add_get("/ws", self._ws)
        app.router.add_get("/api/state", self._api_state)
        app.router.add_post("/api/send", self._api_send)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            await web.TCPSite(runner, host, port).start()
        except OSError as exc:
            await runner.cleanup()
            raise ConfigError(explain_bind_error(exc, host, port)) from None
        self.add_log(f"веб-интерфейс: http://{host}:{port}/")
        return runner
