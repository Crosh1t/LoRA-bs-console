"""Доступ к in-memory/SQLite (пилот и тесты) и MySQL (журнал)."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

_SCHEMA_SQLITE = """
CREATE TABLE IF NOT EXISTS channel_pairs (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL DEFAULT '',
  psch_code TEXT,
  station_code TEXT,
  nsu_dev_eui TEXT NOT NULL,
  conc_dev_eui TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  autosend_sec INTEGER,
  autosend_target TEXT NOT NULL DEFAULT 'conc',
  last_nsu_seen TEXT,
  last_conc_seen TEXT,
  status TEXT NOT NULL DEFAULT 'unknown',
  notes TEXT
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  channel_id INTEGER NOT NULL,
  direction TEXT NOT NULL,
  dev_eui TEXT NOT NULL,
  payload_hex TEXT NOT NULL,
  payload_len INTEGER NOT NULL,
  is_test INTEGER NOT NULL DEFAULT 0,
  rssi REAL,
  snr REAL,
  gateway_id TEXT,
  fcnt INTEGER,
  related_id INTEGER,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS line_test_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  channel_id INTEGER NOT NULL,
  token TEXT NOT NULL,
  ok INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE TABLE IF NOT EXISTS line_test_hops (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL,
  hop_code TEXT NOT NULL,
  ok INTEGER NOT NULL,
  detail TEXT,
  at_ms INTEGER NOT NULL
);
"""

DEFAULT_CHANNEL_ID = 1

_MYSQL_LATIN1_MSG = (
    "Пароль MySQL содержит символы вне Latin-1 (например кириллицу в шаблоне «ЗАМЕНИТЕ»). "
    "Используйте пароль только из ASCII/Latin-1, выберите SQLite в настройках или удалите "
    "configs/console.json и пересоздайте из console.example.json. "
    "(PyMySQL native auth encodes password as latin-1.)"
)


class DatabaseError(Exception):
    """Ошибка конфигурации или подключения к БД."""


def mysql_password_latin1_ok(password: str | None) -> bool:
    if password is None or password == "":
        return True
    try:
        str(password).encode("latin-1")
        return True
    except UnicodeEncodeError:
        return False


def assert_mysql_password_latin1(password: str | None) -> None:
    if not mysql_password_latin1_ok(password):
        raise DatabaseError(_MYSQL_LATIN1_MSG)


def _connect_mysql(cfg: dict):
    import pymysql

    password = cfg.get("password", "") or ""
    assert_mysql_password_latin1(password)
    try:
        return pymysql.connect(
            host=cfg.get("host", "127.0.0.1"),
            port=int(cfg.get("port", 3306)),
            user=cfg["user"],
            password=password,
            database=cfg.get("database", "bs_console"),
            charset="utf8mb4",
            autocommit=True,
            cursorclass=pymysql.cursors.DictCursor,
        )
    except UnicodeEncodeError as exc:
        raise DatabaseError(_MYSQL_LATIN1_MSG) from exc


@dataclass
class ChannelPair:
    id: int
    name: str
    nsu_dev_eui: str
    conc_dev_eui: str
    enabled: bool
    psch_code: Optional[str] = None
    station_code: Optional[str] = None
    autosend_sec: Optional[int] = None
    autosend_target: str = "conc"
    last_nsu_seen: Optional[str] = None
    last_conc_seen: Optional[str] = None
    status: str = "unknown"
    notes: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "psch_code": self.psch_code,
            "station_code": self.station_code,
            "nsu_dev_eui": self.nsu_dev_eui,
            "conc_dev_eui": self.conc_dev_eui,
            "enabled": self.enabled,
            "autosend_sec": self.autosend_sec,
            "autosend_target": self.autosend_target,
            "last_nsu_seen": self.last_nsu_seen,
            "last_conc_seen": self.last_conc_seen,
            "status": self.status,
            "notes": self.notes,
        }


class Database:
    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        raw_driver = cfg.get("driver", "sqlite")
        if raw_driver == "memory":
            raw_driver = "sqlite"
            cfg = {**cfg, "driver": "sqlite", "sqlite_path": ":memory:"}
        self.driver = raw_driver
        self._lock = threading.Lock()
        if self.driver == "sqlite":
            path = cfg.get("sqlite_path", ":memory:")
            self._conn = sqlite3.connect(path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.executescript(_SCHEMA_SQLITE)
            self._ensure_sqlite_columns()
            self._seed_sqlite()
            self._purge_extra_channels()
        else:
            self._conn = _connect_mysql(cfg)
            self._purge_extra_channels()

    def _ensure_sqlite_columns(self) -> None:
        cur = self._conn.cursor()
        cur.execute("PRAGMA table_info(channel_pairs)")
        cols = {row[1] for row in cur.fetchall()}
        if "autosend_target" not in cols:
            cur.execute(
                "ALTER TABLE channel_pairs ADD COLUMN autosend_target TEXT NOT NULL DEFAULT 'conc'"
            )
            self._conn.commit()

    def _seed_sqlite(self) -> None:
        cur = self._conn.cursor()
        cur.execute(
            "INSERT OR IGNORE INTO channel_pairs (id,name,psch_code,nsu_dev_eui,conc_dev_eui,enabled) "
            "VALUES (?,?,?,?,?,?)",
            (DEFAULT_CHANNEL_ID, "Пара SH-2", "01", "0000000000000001", "0000000000000011", 0),
        )
        self._conn.commit()

    def _purge_extra_channels(self) -> None:
        """Оставить одну пару channel_pairs (id=1); см. migrations/002_single_channel.sql."""
        ph = "%s" if self.driver == "mysql" else "?"
        extra = (2, 3, 4)
        with self.cursor() as cur:
            for cid in extra:
                cur.execute(
                    f"DELETE FROM line_test_hops WHERE run_id IN "
                    f"(SELECT id FROM line_test_runs WHERE channel_id={ph})",
                    (cid,),
                )
                cur.execute(f"DELETE FROM line_test_runs WHERE channel_id={ph}", (cid,))
                cur.execute(f"DELETE FROM messages WHERE channel_id={ph}", (cid,))
                cur.execute(f"DELETE FROM channel_pairs WHERE id={ph}", (cid,))
            if self.driver == "sqlite":
                self._conn.commit()

    @contextmanager
    def cursor(self) -> Iterator[Any]:
        with self._lock:
            cur = self._conn.cursor()
            try:
                yield cur
            finally:
                cur.close()

    def close(self) -> None:
        self._conn.close()

    def list_channels(self) -> List[ChannelPair]:
        with self.cursor() as cur:
            cur.execute("SELECT * FROM channel_pairs ORDER BY id")
            rows = cur.fetchall()
        return [self._row_channel(r) for r in rows]

    def get_channel(self, cid: int) -> Optional[ChannelPair]:
        with self.cursor() as cur:
            cur.execute("SELECT * FROM channel_pairs WHERE id = %s" if self.driver == "mysql" else "SELECT * FROM channel_pairs WHERE id = ?", (cid,))
            row = cur.fetchone()
        return self._row_channel(row) if row else None

    def find_by_eui(self, eui: str) -> Optional[tuple[ChannelPair, str]]:
        eui = eui.upper().replace("-", "")
        with self.cursor() as cur:
            q = "SELECT * FROM channel_pairs WHERE UPPER(REPLACE(nsu_dev_eui,'-','')) = %s OR UPPER(REPLACE(conc_dev_eui,'-','')) = %s"
            if self.driver == "sqlite":
                q = "SELECT * FROM channel_pairs WHERE UPPER(REPLACE(nsu_dev_eui,'-','')) = ? OR UPPER(REPLACE(conc_dev_eui,'-','')) = ?"
            cur.execute(q, (eui, eui))
            row = cur.fetchone()
        if not row:
            return None
        ch = self._row_channel(row)
        side = "nsu" if eui == ch.nsu_dev_eui.upper() else "conc"
        return ch, side

    @staticmethod
    def _norm_autosend_target(val: Optional[str]) -> str:
        v = (val or "conc").lower()
        return v if v in ("conc", "nsu", "both") else "conc"

    def upsert_channel(self, data: dict) -> ChannelPair:
        cid = int(data["id"])
        ph = "%s" if self.driver == "mysql" else "?"
        target = self._norm_autosend_target(data.get("autosend_target"))
        fields = (
            data.get("name", f"Пара {cid}"),
            data.get("psch_code"),
            data.get("station_code"),
            data["nsu_dev_eui"].upper().replace("-", ""),
            data["conc_dev_eui"].upper().replace("-", ""),
            1 if data.get("enabled", True) else 0,
            data.get("autosend_sec"),
            target,
            data.get("notes"),
            cid,
        )
        sql = f"""UPDATE channel_pairs SET name={ph}, psch_code={ph}, station_code={ph},
            nsu_dev_eui={ph}, conc_dev_eui={ph}, enabled={ph}, autosend_sec={ph},
            autosend_target={ph}, notes={ph}
            WHERE id={ph}"""
        with self.cursor() as cur:
            cur.execute(sql, fields)
            if getattr(cur, "rowcount", 0) == 0:
                cur.execute(
                    f"INSERT INTO channel_pairs (id,name,psch_code,station_code,nsu_dev_eui,conc_dev_eui,"
                    f"enabled,autosend_sec,autosend_target,notes) "
                    f"VALUES ({','.join([ph]*10)})",
                    (cid, *fields[:-1]),
                )
            if self.driver == "sqlite":
                self._conn.commit()
        ch = self.get_channel(cid)
        assert ch
        return ch

    def touch_seen(self, cid: int, side: str, when: Optional[datetime] = None) -> None:
        when_s = (when or datetime.utcnow()).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        col = "last_nsu_seen" if side == "nsu" else "last_conc_seen"
        ph = "%s" if self.driver == "mysql" else "?"
        with self.cursor() as cur:
            cur.execute(f"UPDATE channel_pairs SET {col}={ph}, status={ph} WHERE id={ph}", (when_s, "online", cid))
            if self.driver == "sqlite":
                self._conn.commit()

    def insert_message(self, **kw: Any) -> int:
        cols = (
            "channel_id", "direction", "dev_eui", "payload_hex", "payload_len",
            "is_test", "rssi", "snr", "gateway_id", "fcnt", "related_id",
        )
        ph = "%s" if self.driver == "mysql" else "?"
        vals = tuple(kw.get(c) for c in cols)
        with self.cursor() as cur:
            cur.execute(
                f"INSERT INTO messages ({','.join(cols)}) VALUES ({','.join([ph]*len(cols))})",
                vals,
            )
            if self.driver == "sqlite":
                self._conn.commit()
                return int(cur.lastrowid)
            return int(cur.lastrowid)

    def save_line_test(self, summary: dict) -> int:
        ph = "%s" if self.driver == "mysql" else "?"
        started = datetime.utcfromtimestamp(summary["started_ms"] / 1000.0).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        finished = None
        if summary.get("finished_ms"):
            finished = datetime.utcfromtimestamp(summary["finished_ms"] / 1000.0).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        with self.cursor() as cur:
            cur.execute(
                f"INSERT INTO line_test_runs (channel_id, token, ok, started_at, finished_at) VALUES ({ph},{ph},{ph},{ph},{ph})",
                (summary["channel_id"], summary["token"], 1 if summary["ok"] else 0, started, finished),
            )
            run_id = int(cur.lastrowid)
            for hop in summary["hops"]:
                cur.execute(
                    f"INSERT INTO line_test_hops (run_id, hop_code, ok, detail, at_ms) VALUES ({ph},{ph},{ph},{ph},{ph})",
                    (run_id, hop["hop"], 1 if hop["ok"] else 0, hop.get("detail"), hop.get("at_ms", 0)),
                )
            if self.driver == "sqlite":
                self._conn.commit()
        return run_id

    def recent_messages(self, channel_id: Optional[int] = None, limit: int = 100) -> List[dict]:
        ph = "%s" if self.driver == "mysql" else "?"
        with self.cursor() as cur:
            if channel_id:
                cur.execute(
                    f"SELECT * FROM messages WHERE channel_id={ph} ORDER BY id DESC LIMIT {ph}",
                    (channel_id, limit),
                )
            else:
                cur.execute(f"SELECT * FROM messages ORDER BY id DESC LIMIT {ph}", (limit,))
            rows = cur.fetchall()
        return [dict(r) for r in rows]

    def recent_line_tests(self, channel_id: Optional[int] = None, limit: int = 20) -> List[dict]:
        ph = "%s" if self.driver == "mysql" else "?"
        with self.cursor() as cur:
            if channel_id:
                cur.execute(
                    f"SELECT * FROM line_test_runs WHERE channel_id={ph} ORDER BY id DESC LIMIT {ph}",
                    (channel_id, limit),
                )
            else:
                cur.execute(f"SELECT * FROM line_test_runs ORDER BY id DESC LIMIT {ph}", (limit,))
            return [dict(r) for r in cur.fetchall()]

    @staticmethod
    def _row_channel(row: Any) -> ChannelPair:
        if isinstance(row, sqlite3.Row):
            row = dict(row)
        return ChannelPair(
            id=int(row["id"]),
            name=row["name"],
            nsu_dev_eui=str(row["nsu_dev_eui"]).upper(),
            conc_dev_eui=str(row["conc_dev_eui"]).upper(),
            enabled=bool(row["enabled"]),
            psch_code=row.get("psch_code"),
            station_code=row.get("station_code"),
            autosend_sec=row.get("autosend_sec"),
            autosend_target=Database._norm_autosend_target(row.get("autosend_target")),
            last_nsu_seen=str(row["last_nsu_seen"]) if row.get("last_nsu_seen") else None,
            last_conc_seen=str(row["last_conc_seen"]) if row.get("last_conc_seen") else None,
            status=row.get("status") or "unknown",
            notes=row.get("notes"),
        )


def load_config_db(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")).get("database", {})