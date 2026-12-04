"""Загрузка/сохранение configs/console.json и проверка готовности к работе."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Tuple

PLACEHOLDER_MARKS = ("ЗАМЕНИТЕ", "CHANGE_ME", "CHANGE", "XXXX")
LEGACY_MYSQL_PLACEHOLDER = "ЗАМЕНИТЕ"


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


def sqlite_default_database() -> Dict[str, Any]:
    return {"driver": "sqlite", "sqlite_path": "data/bs_console.db"}


def mysql_needs_sqlite_fallback(db_cfg: dict) -> bool:
    if db_cfg.get("driver", "sqlite") != "mysql":
        return False
    pwd = db_cfg.get("password") or ""
    if pwd == LEGACY_MYSQL_PLACEHOLDER:
        return True
    from .db import mysql_password_latin1_ok

    if not mysql_password_latin1_ok(pwd):
        return True
    return False


def apply_sqlite_fallback(cfg: dict, example_path: Path | None = None) -> Tuple[dict, bool]:
    """Старый шаблон MySQL с «ЗАМЕНИТЕ» или non-latin1 паролем → SQLite."""
    db = cfg.get("database") or {}
    if not mysql_needs_sqlite_fallback(db):
        return cfg, False
    example_db = sqlite_default_database()
    if example_path and example_path.is_file():
        ex_db = load_config(example_path).get("database") or {}
        if ex_db.get("driver") == "sqlite":
            example_db = {
                "driver": "sqlite",
                "sqlite_path": ex_db.get("sqlite_path", "data/bs_console.db"),
            }
    return {**cfg, "database": dict(example_db)}, True


def test_database(db_cfg: dict) -> Tuple[bool, str]:
    from .db import Database, DatabaseError

    cfg = dict(db_cfg)
    if cfg.get("driver", "sqlite") == "mysql":
        pwd = cfg.get("password") or ""
        from .db import assert_mysql_password_latin1

        try:
            assert_mysql_password_latin1(pwd)
        except DatabaseError as exc:
            return False, str(exc)
    try:
        db = Database(cfg)
        db.list_channels()
        db.close()
        return True, "подключение к БД успешно"
    except DatabaseError as exc:
        return False, str(exc)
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