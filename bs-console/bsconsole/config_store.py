"""Загрузка/сохранение configs/console.json и проверка готовности к работе."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .db import DEFAULT_CHANNEL_ID

PLACEHOLDER_MARKS = ("ЗАМЕНИТЕ", "CHANGE_ME", "CHANGE", "XXXX")
LEGACY_MYSQL_PLACEHOLDER = "ЗАМЕНИТЕ"

CHANNEL_CONFIG_KEYS = (
    "name",
    "nsu_dev_eui",
    "conc_dev_eui",
    "enabled",
    "autosend_sec",
    "autosend_target",
    "psch_code",
)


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


def _database_driver(db_cfg: dict) -> str:
    return (db_cfg or {}).get("driver", "memory")


def resolve_database_config(db_cfg: dict, config_dir: Path) -> dict:
    """Нормализация database для runtime: memory → SQLite :memory:; sqlite — абсолютный путь к файлу."""
    out = {**db_cfg}
    driver = _database_driver(out)
    if driver == "memory":
        return {"driver": "sqlite", "sqlite_path": ":memory:", "_config_driver": "memory"}
    if driver != "sqlite":
        return out
    raw = out.get("sqlite_path", "data/bs_console.db")
    if raw == ":memory:":
        out["sqlite_path"] = ":memory:"
        return out
    sp = Path(raw)
    if not sp.is_absolute():
        sp = (config_dir.parent / raw).resolve()
    out["sqlite_path"] = str(sp)
    sp.parent.mkdir(parents=True, exist_ok=True)
    return out


def resolve_sqlite_path(db_cfg: dict, config_dir: Path) -> dict:
    """Совместимость: то же, что resolve_database_config."""
    return resolve_database_config(db_cfg, config_dir)


def memory_default_database() -> Dict[str, Any]:
    return {"driver": "memory"}


def sqlite_default_database() -> Dict[str, Any]:
    return {"driver": "sqlite", "sqlite_path": "data/bs_console.db"}


def pilot_default_database() -> Dict[str, Any]:
    return memory_default_database()


def mysql_needs_sqlite_fallback(db_cfg: dict) -> bool:
    if _database_driver(db_cfg) != "mysql":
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
    example_db = pilot_default_database()
    if example_path and example_path.is_file():
        ex_db = load_config(example_path).get("database") or {}
        if ex_db.get("driver") in ("memory", "sqlite", "mysql"):
            example_db = dict(ex_db)
    return {**cfg, "database": dict(example_db)}, True


def test_database(db_cfg: dict, config_dir: Optional[Path] = None) -> Tuple[bool, str]:
    from .db import Database, DatabaseError

    cfg = dict(db_cfg)
    if config_dir is not None:
        cfg = resolve_database_config(cfg, config_dir)
    elif _database_driver(cfg) == "memory":
        cfg = {"driver": "sqlite", "sqlite_path": ":memory:"}
    if _database_driver(db_cfg) == "mysql":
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
    driver = _database_driver(db)
    if driver == "mysql" and is_placeholder(db.get("password")):
        return True
    if driver == "mysql":
        ok, _ = test_database(db)
        if not ok:
            return True
    return False


def channel_block_from_config(cfg: dict) -> Optional[dict]:
    block = cfg.get("channel")
    if not isinstance(block, dict):
        return None
    out: Dict[str, Any] = {"id": DEFAULT_CHANNEL_ID}
    for key in CHANNEL_CONFIG_KEYS:
        if key in block:
            out[key] = block[key]
    return out if len(out) > 1 else None


def channel_dict_to_config_block(ch: dict) -> dict:
    block: Dict[str, Any] = {}
    for key in CHANNEL_CONFIG_KEYS:
        if key not in ch:
            continue
        val = ch[key]
        if key == "enabled":
            block[key] = bool(val)
        elif key == "autosend_sec" and val is not None:
            block[key] = int(val)
        else:
            block[key] = val
    return block


def apply_channel_to_config(cfg: dict, ch: dict) -> dict:
    block = channel_dict_to_config_block(ch)
    if not block:
        return cfg
    return {**cfg, "channel": block}


def persist_config(cfg: dict, path: Path) -> None:
    """Сохранить console.json без служебных полей runtime БД."""
    db = dict(cfg.get("database") or {})
    db.pop("_config_driver", None)
    if db.get("driver") == "sqlite" and db.get("sqlite_path") == ":memory:":
        db = {"driver": "memory"}
    out = {**cfg, "database": db}
    save_config(path, out)


def public_settings(cfg: dict) -> dict:
    """Копия настроек для API (пароли без маскирования — локальный UI)."""
    db = dict(cfg.get("database") or {})
    db.pop("_config_driver", None)
    driver = _database_driver(db)
    if driver == "sqlite" and db.get("sqlite_path") == ":memory:":
        db = {"driver": "memory"}
    out = {
        "title": cfg.get("title", "BS Console"),
        "bench_mode": bool(cfg.get("bench_mode", False)),
        "log_level": cfg.get("log_level", "INFO"),
        "line_test_timeout_sec": cfg.get("line_test_timeout_sec", 45),
        "autosend_min_sec": cfg.get("autosend_min_sec", 1),
        "server": dict(cfg.get("server") or {}),
        "database": db if db else {"driver": "memory"},
        "web": dict(cfg.get("web") or {"host": "127.0.0.1", "port": 8090}),
    }
    ch = cfg.get("channel")
    if isinstance(ch, dict):
        out["channel"] = dict(ch)
    return out


def merge_settings(current: dict, patch: dict) -> dict:
    out = {**current}
    for key in ("title", "bench_mode", "log_level", "line_test_timeout_sec", "autosend_min_sec"):
        if key in patch:
            out[key] = patch[key] if key != "bench_mode" else bool(patch[key])
    if "server" in patch and isinstance(patch["server"], dict):
        out["server"] = {**(out.get("server") or {}), **patch["server"]}
    if "database" in patch and isinstance(patch["database"], dict):
        out["database"] = {**(out.get("database") or {}), **patch["database"]}
    if "web" in patch and isinstance(patch["web"], dict):
        out["web"] = {**(out.get("web") or {}), **patch["web"]}
    return out