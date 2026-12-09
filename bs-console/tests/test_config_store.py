import tempfile
import unittest
from pathlib import Path

from bsconsole.config_store import (
    apply_channel_to_config,
    apply_sqlite_fallback,
    channel_block_from_config,
    channel_dict_to_config_block,
    is_placeholder,
    load_config,
    merge_settings,
    mysql_needs_sqlite_fallback,
    needs_setup,
    persist_config,
    public_settings,
    resolve_database_config,
    resolve_sqlite_path,
    save_config,
    test_database,
)
from bsconsole.db import DEFAULT_CHANNEL_ID


class TestConfigStore(unittest.TestCase):
    def test_placeholder(self):
        self.assertTrue(is_placeholder("ЗАМЕНИТЕ"))
        self.assertFalse(is_placeholder("secret"))

    def test_sqlite_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "configs" / "console.json"
            cfg = {
                "server": {"password": "ok"},
                "database": {"driver": "sqlite", "sqlite_path": "data/t.db"},
            }
            save_config(p, cfg)
            loaded = load_config(p)
            self.assertEqual(loaded["database"]["sqlite_path"], "data/t.db")

    def test_needs_setup_password(self):
        cfg = {"server": {"password": "ЗАМЕНИТЕ"}, "database": {"driver": "sqlite", "sqlite_path": ":memory:"}}
        self.assertTrue(needs_setup(cfg))

    def test_sqlite_connection(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "x.db"
            ok, msg = test_database({"driver": "sqlite", "sqlite_path": str(db_path)})
            self.assertTrue(ok, msg)

    def test_merge_settings(self):
        base = {"server": {"url": "ws://a/", "login": "u"}, "database": {"driver": "sqlite"}}
        out = merge_settings(base, {"server": {"password": "p"}, "title": "T"})
        self.assertEqual(out["server"]["url"], "ws://a/")
        self.assertEqual(out["server"]["password"], "p")
        self.assertEqual(out["title"], "T")

    def test_bench_mode_in_settings(self):
        s = public_settings({"bench_mode": True, "database": {"driver": "memory"}})
        self.assertTrue(s["bench_mode"])
        merged = merge_settings({"bench_mode": False}, {"bench_mode": True})
        self.assertTrue(merged["bench_mode"])

    def test_mysql_password_charset_precheck(self):
        ok, msg = test_database(
            {
                "driver": "mysql",
                "host": "127.0.0.1",
                "user": "u",
                "password": "ЗАМЕНИТЕ",
                "database": "bs_console",
            }
        )
        self.assertFalse(ok)
        self.assertIn("Latin-1", msg)

    def test_sqlite_fallback_legacy_mysql(self):
        cfg = {
            "server": {"password": "ok"},
            "database": {"driver": "mysql", "password": "ЗАМЕНИТЕ", "user": "x"},
        }
        self.assertTrue(mysql_needs_sqlite_fallback(cfg["database"]))
        out, fixed = apply_sqlite_fallback(cfg)
        self.assertTrue(fixed)
        self.assertEqual(out["database"]["driver"], "memory")

    def test_memory_database_connection(self):
        ok, msg = test_database({"driver": "memory"})
        self.assertTrue(ok, msg)

    def test_resolve_memory_to_runtime(self):
        with tempfile.TemporaryDirectory() as td:
            config_dir = Path(td) / "configs"
            config_dir.mkdir()
            out = resolve_database_config({"driver": "memory"}, config_dir)
            self.assertEqual(out["sqlite_path"], ":memory:")

    def test_channel_block_roundtrip(self):
        cfg = {
            "channel": {
                "name": "T",
                "nsu_dev_eui": "aa",
                "conc_dev_eui": "bb",
                "enabled": True,
                "autosend_target": "both",
            }
        }
        boot = channel_block_from_config(cfg)
        self.assertEqual(boot["id"], DEFAULT_CHANNEL_ID)
        self.assertEqual(boot["name"], "T")
        block = channel_dict_to_config_block(boot)
        self.assertEqual(block["autosend_target"], "both")
        merged = apply_channel_to_config({"server": {}}, boot)
        self.assertIn("channel", merged)

    def test_persist_config_strips_memory_sqlite(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "console.json"
            persist_config(
                {"database": {"driver": "sqlite", "sqlite_path": ":memory:"}, "server": {"password": "x"}},
                p,
            )
            loaded = load_config(p)
            self.assertEqual(loaded["database"]["driver"], "memory")

    def test_resolve_sqlite_creates_parent(self):
        with tempfile.TemporaryDirectory() as td:
            config_dir = Path(td) / "configs"
            config_dir.mkdir()
            out = resolve_sqlite_path({"driver": "sqlite", "sqlite_path": "data/sub/x.db"}, config_dir)
            self.assertTrue(Path(out["sqlite_path"]).parent.exists())


if __name__ == "__main__":
    unittest.main()