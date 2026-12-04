"""Веб-интерфейс консоли (aiohttp)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Set

from aiohttp import WSMsgType, web

from .app import BsConsoleApp

STATIC = Path(__file__).parent / "static"


def build_app(core: BsConsoleApp) -> web.Application:
    app = web.Application()
    sockets: Set[web.WebSocketResponse] = set()

    def broadcast(obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False, default=str)
        for ws in list(sockets):
            if ws.closed:
                sockets.discard(ws)
                continue
            asyncio.ensure_future(ws.send_str(data))

    @web.middleware
    async def push_updates(request: web.Request, handler):
        resp = await handler(request)
        return resp

    app.middlewares.append(push_updates)

    async def index(_: web.Request) -> web.Response:
        return web.FileResponse(STATIC / "index.html")

    async def api_snapshot(_: web.Request) -> web.Response:
        return web.json_response(core.snapshot(), dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str))

    async def api_channels(request: web.Request) -> web.Response:
        if request.method == "GET":
            return web.json_response([c.to_dict() for c in core.db.list_channels()])
        body = await request.json()
        ch = core.update_channel(body)
        broadcast({"event": "snapshot", **core.snapshot()})
        return web.json_response(ch.to_dict())

    async def api_line_test(request: web.Request) -> web.Response:
        cid = int(request.match_info["id"])
        mode = None
        if request.method == "POST" and request.can_read_body:
            try:
                body = await request.json()
                mode = body.get("mode")
            except (ValueError, json.JSONDecodeError):
                pass
        if mode is None:
            mode = request.query.get("mode")
        try:
            summary = await core.run_line_test(cid, mode)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        broadcast({"event": "line_test", "result": summary})
        return web.json_response(summary)

    async def api_autosend(request: web.Request) -> web.Response:
        body = await request.json()
        cid = int(body["channel_id"])
        sec = body.get("interval_sec")
        ch = core.db.get_channel(cid)
        if not ch:
            return web.json_response({"error": "канал не найден"}, status=404)
        data = ch.to_dict()
        data["autosend_sec"] = int(sec) if sec else None
        core.update_channel(data)
        return web.json_response({"ok": True, "autosend_sec": data["autosend_sec"]})

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        sockets.add(ws)
        snap = core.snapshot()
        snap["channels"] = [c.to_dict() for c in core.db.list_channels()]
        await ws.send_str(json.dumps({"event": "snapshot", **snap}, ensure_ascii=False, default=str))
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    req = json.loads(msg.data)
                except ValueError:
                    continue
                if req.get("action") == "line_test":
                    cid = int(req.get("channel_id", 0))
                    summary = await core.run_line_test(cid, req.get("mode"))
                    await ws.send_str(json.dumps({"event": "line_test", "result": summary}, ensure_ascii=False))
                elif req.get("action") == "refresh":
                    snap = core.snapshot()
                    snap["channels"] = [c.to_dict() for c in core.db.list_channels()]
                    await ws.send_str(json.dumps({"event": "snapshot", **snap}, ensure_ascii=False, default=str))
        finally:
            sockets.discard(ws)
        return ws

    app.router.add_get("/", index)
    app.router.add_get("/api/snapshot", api_snapshot)
    app.router.add_route("*", "/api/channels", api_channels)
    app.router.add_post("/api/channels/{id}/line-test", api_line_test)
    app.router.add_post("/api/autosend", api_autosend)
    app.router.add_get("/ws", ws_handler)
    app.router.add_static("/static", STATIC)
    return app


async def run_web(core: BsConsoleApp, host: str, port: int) -> None:
    app = build_app(core)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()