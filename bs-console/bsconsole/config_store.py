"""Загрузка/сохранение configs/console.json и проверка готовности к работе."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Tuple

PLACEHOLDER_MARKS = ("ЗАМЕНИТЕ", "CHANGE", "XXXX")


def is_placeholder(value: str | None) -> bool:
    if not value:
        return True
    text = str(value)
    upper = text.upper()
    return any(m in text or m in upper for m in PLACEHOLDER_MARKS)


def load_config(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save_config(path: Path, cfg: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def resolve_sqlite_path(db_cfg: dict, config_dir: Path) -> dict:
    out = {**db_cfg}
    if out.get("driver", "sqlite") != "sqlite":
        return out
    raw = out.get("sqlite_path", "data/bs_console.db")
    sp = Path(raw)
    if not sp.is_absolute():
        sp = (config_dir.parent / raw).resolve()
    out["sqlite_path"] = str(sp)
    sp.parent.mkdir(parents=True, exist_ok=True)
    return out


def test_database(db_cfg: dict) -> Tuple[bool, str]:
    from .db import Database

    cfg = dict(db_cfg)
    try:
        db = Database(cfg)
        db.list_channels()
        db.close()
        return True, "подключение к БД успешно"
    except Exception as exc:
        return False, str(exc)


def needs_setup(cfg: dict) -> bool:
    srv = cfg.get("server") or {}
    if is_placeholder(srv.get("password")):
        return True
    db = cfg.get("database") or {}
    driver = db.get("driver", "sqlite")
    if driver == "mysql" and is_placeholder(db.get("password")):
        return True
    if driver == "mysql":
        ok, _ = test_database(db)
        if not ok:
            return True
    return False


def public_settings(cfg: dict) -> dict:
    """Копия настроек для API (пароли без маскирования — локальный UI)."""
    return {
        "title": cfg.get("title", "BS Console"),
        "log_level": cfg.get("log_level", "INFO"),
        "line_test_timeout_sec": cfg.get("line_test_timeout_sec", 45),
        "autosend_min_sec": cfg.get("autosend_min_sec", 1),
        "server": dict(cfg.get("server") or {}),
        "database": dict(cfg.get("database") or {}),
        "web": dict(cfg.get("web") or {"host": "127.0.0.1", "port": 8090}),
    }


def merge_settings(current: dict, patch: dict) -> dict:
    out = {**current}
    for key in ("title", "log_level", "line_test_timeout_sec", "autosend_min_sec"):
        if key in patch:
            out[key] = patch[key]
    if "server" in patch and isinstance(patch["server"], dict):
        out["server"] = {**(out.get("server") or {}), **patch["server"]}
    if "database" in patch and isinstance(patch["database"], dict):
        out["database"] = {**(out.get("database") or {}), **patch["database"]}
    if "web" in patch and isinstance(patch["web"], dict):
        out["web"] = {**(out.get("web") or {}), **patch["web"]}
    return out