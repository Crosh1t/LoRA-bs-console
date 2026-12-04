"""python -m bsconsole --config configs/console.json"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import webbrowser
from pathlib import Path

from .app import BsConsoleApp
from .db import Database
from .webui import run_web


def main() -> None:
    ap = argparse.ArgumentParser(description="BS Console — консоль LoRaWAN / САИ ПС")
    ap.add_argument("--config", default="configs/console.json")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    cfg_path = Path(args.config)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    logging.basicConfig(level=getattr(logging, cfg.get("log_level", "INFO").upper(), logging.INFO))
    db_cfg = cfg.get("database", {})
    if db_cfg.get("driver") != "sqlite":
        db_cfg = {**db_cfg}
    db = Database(db_cfg)
    core = BsConsoleApp(cfg, db)
    web_cfg = cfg.get("web", {})

    async def _run() -> None:
        await core.start_background()
        host = web_cfg.get("host", "127.0.0.1")
        port = int(web_cfg.get("port", 8090))
        await run_web(core, host, port)
        url = f"http://{host}:{port}/"
        print(f"BS Console: {url}")
        if not args.no_browser and host in ("127.0.0.1", "localhost"):
            webbrowser.open(url)
        try:
            while True:
                await asyncio.sleep(3600)
        finally:
            await core.stop()
            db.close()

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()