"""Веб-интерфейс консоли (aiohttp)."""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Dict, Optional, Set

from aiohttp import WSMsgType, web

from .app import BsConsoleApp
from .db import DEFAULT_CHANNEL_ID
from .config_store import (
    apply_channel_to_config,
    merge_settings,
    needs_setup,
    persist_config,
    public_settings,
    resolve_database_config,
    test_database,
)

STATIC = Path(__file__).parent / "static"
log = logging.getLogger("bsconsole.web")


@dataclass
class WebContext:
    core: BsConsoleApp
    config_path: Path
    config_dir: Path
    get_cfg: Callable[[], dict]
    set_cfg: Callable[[dict], None]
    on_settings_saved: Optional[Callable[[dict, dict], Awaitable[Dict]]] = None

    def snapshot_payload(self) -> dict:
        return self.core.snapshot(
            setup_required=needs_setup(self.get_cfg()),
            settings=public_settings(self.get_cfg()),
        )


def build_app(ctx: WebContext) -> web.Application:
    app = web.Application()
    sockets: Set[web.WebSocketResponse] = set()

    def broadcast(obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False, default=str)
        for ws in list(sockets):
            if ws.closed:
                sockets.discard(ws)
                continue
            asyncio.ensure_future(ws.send_str(data))

    async def index(_: web.Request) -> web.Response:
        return web.FileResponse(STATIC / "index.html")

    async def api_snapshot(_: web.Request) -> web.Response:
        snap = ctx.snapshot_payload()
        return web.json_response(snap, dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str))

    async def api_settings(request: web.Request) -> web.Response:
        if request.method == "GET":
            return web.json_response(
                {
                    "settings": public_settings(ctx.get_cfg()),
                    "setup_required": needs_setup(ctx.get_cfg()),
                },
                dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str),
            )
        body = await request.json()
        prev = ctx.get_cfg()
        merged = merge_settings(prev, body)
        user_db = dict(merged.get("database") or {})
        db_ok, db_msg = test_database(user_db, ctx.config_dir)
        if not db_ok:
            return web.json_response(
                {
                    "ok": False,
                    "db_ok": False,
                    "db_message": db_msg,
                    "error": db_msg,
                },
                status=400,
                dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str),
            )
        merged["database"] = user_db
        persist_config(merged, ctx.config_path)
        ctx.set_cfg(merged)
        ctx.core.title = merged.get("title", ctx.core.title)
        ctx.core.bench_mode = bool(merged.get("bench_mode", False))
        server_changed = (prev.get("server") or {}) != (merged.get("server") or {})
        restart_web = (prev.get("web") or {}) != (merged.get("web") or {})
        restart_db = (prev.get("database") or {}) != (merged.get("database") or {})
        transport_note = ""
        if server_changed:
            await ctx.core.reload_transport(merged["server"])
            transport_note = "транспорт Vega переподключён"
        extra = {}
        if ctx.on_settings_saved:
            extra = await ctx.on_settings_saved(merged, {"db_ok": db_ok, "restart_db": restart_db})
        resp = {
            "ok": True,
            "db_ok": db_ok,
            "db_message": db_msg,
            "transport_note": transport_note,
            "setup_required": needs_setup(merged),
            "restart_web": restart_web,
            "restart_db": restart_db,
            **extra,
        }
        broadcast({"event": "snapshot", **ctx.snapshot_payload()})
        return web.json_response(resp, dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str))

    async def api_channels(request: web.Request) -> web.Response:
        if request.method == "GET":
            return web.json_response([c.to_dict() for c in ctx.core.db.list_channels()])
        body = await request.json()
        if int(body.get("id", DEFAULT_CHANNEL_ID)) != DEFAULT_CHANNEL_ID:
            return web.json_response(
                {"error": f"допустим только канал {DEFAULT_CHANNEL_ID}"},
                status=400,
            )
        ch = ctx.core.update_channel(body)
        cfg = apply_channel_to_config(ctx.get_cfg(), ch.to_dict())
        persist_config(cfg, ctx.config_path)
        ctx.set_cfg(cfg)
        broadcast({"event": "snapshot", **ctx.snapshot_payload()})
        return web.json_response(ch.to_dict())

    async def api_line_test(request: web.Request) -> web.Response:
        cid = int(request.match_info["id"])
        if cid != DEFAULT_CHANNEL_ID:
            return web.json_response({"error": "канал не найден"}, status=404)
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
            summary = await ctx.core.run_line_test(cid, mode)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        broadcast({"event": "line_test", "result": summary})
        return web.json_response(summary)

    async def api_autosend(request: web.Request) -> web.Response:
        body = await request.json()
        cid = int(body["channel_id"])
        sec = body.get("interval_sec")
        ch = ctx.core.db.get_channel(cid)
        if not ch:
            return web.json_response({"error": "канал не найден"}, status=404)
        data = ch.to_dict()
        data["autosend_sec"] = int(sec) if sec else None
        ch = ctx.core.update_channel(data)
        cfg = apply_channel_to_config(ctx.get_cfg(), ch.to_dict())
        persist_config(cfg, ctx.config_path)
        ctx.set_cfg(cfg)
        return web.json_response({"ok": True, "autosend_sec": data["autosend_sec"]})

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        sockets.add(ws)
        await ws.send_str(
            json.dumps({"event": "snapshot", **ctx.snapshot_payload()}, ensure_ascii=False, default=str)
        )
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
                    summary = await ctx.core.run_line_test(cid, req.get("mode"))
                    await ws.send_str(
                        json.dumps({"event": "line_test", "result": summary}, ensure_ascii=False)
                    )
                elif req.get("action") == "refresh":
                    await ws.send_str(
                        json.dumps({"event": "snapshot", **ctx.snapshot_payload()}, ensure_ascii=False, default=str)
                    )
        finally:
            sockets.discard(ws)
        return ws

    app.router.add_get("/", index)
    app.router.add_get("/api/snapshot", api_snapshot)
    app.router.add_get("/api/settings", api_settings)
    app.router.add_post("/api/settings", api_settings)
    app.router.add_route("*", "/api/channels", api_channels)
    app.router.add_post("/api/channels/{id}/line-test", api_line_test)
    app.router.add_post("/api/autosend", api_autosend)
    app.router.add_get("/ws", ws_handler)
    app.router.add_static("/static", STATIC)
    return app


async def run_web(ctx: WebContext, host: str, port: int) -> None:
    app = build_app(ctx)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()