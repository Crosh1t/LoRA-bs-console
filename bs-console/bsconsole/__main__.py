"""python -m bsconsole --config configs/console.json"""
from __future__ import annotations

import argparse
import asyncio
import logging
import webbrowser
from pathlib import Path

from .app import BsConsoleApp
from .config_store import load_config, needs_setup, resolve_sqlite_path
from .db import Database
from .webui import WebContext, run_web


def _ensure_console_json(example: Path, target: Path) -> None:
    if not target.is_file() and example.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description="BS Console — консоль LoRaWAN / САИ ПС")
    ap.add_argument("--config", default="configs/console.json")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    cfg_path = Path(args.config).resolve()
    config_dir = cfg_path.parent
    _ensure_console_json(config_dir / "console.example.json", cfg_path)
    cfg_holder: dict = {"data": load_config(cfg_path)}

    def get_cfg() -> dict:
        return cfg_holder["data"]

    def set_cfg(c: dict) -> None:
        cfg_holder["data"] = c

    cfg = get_cfg()
    logging.basicConfig(level=getattr(logging, cfg.get("log_level", "INFO").upper(), logging.INFO))
    db_cfg = resolve_sqlite_path(cfg.get("database", {}), config_dir)
    cfg["database"] = db_cfg
    db = Database(db_cfg)
    core = BsConsoleApp(cfg, db)
    web_cfg = cfg.get("web", {})

    async def on_settings_saved(merged: dict, meta: dict) -> dict:
        if meta.get("restart_db"):
            logging.getLogger("bsconsole").warning(
                "Изменилась секция database — перезапустите BS Console, чтобы применить новое подключение"
            )
        if merged.get("log_level"):
            logging.getLogger().setLevel(
                getattr(logging, str(merged["log_level"]).upper(), logging.INFO)
            )
        return {}

    ctx = WebContext(
        core=core,
        config_path=cfg_path,
        config_dir=config_dir,
        get_cfg=get_cfg,
        set_cfg=set_cfg,
        on_settings_saved=on_settings_saved,
    )

    async def _run() -> None:
        await core.start_background()
        host = web_cfg.get("host", "127.0.0.1")
        port = int(web_cfg.get("port", 8090))
        await run_web(ctx, host, port)
        url = f"http://{host}:{port}/"
        print(f"BS Console: {url}")
        if needs_setup(cfg):
            print("Первый запуск: откройте «Настройки» и укажите Vega Server и при необходимости MySQL.")
        if not args.no_browser and host in ("127.0.0.1", "localhost"):
            webbrowser.open(url + ("?setup=1" if needs_setup(cfg) else ""))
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