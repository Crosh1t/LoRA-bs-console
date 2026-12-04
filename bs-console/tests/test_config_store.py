import tempfile
import unittest
from pathlib import Path

from bsconsole.config_store import (
    is_placeholder,
    load_config,
    merge_settings,
    needs_setup,
    resolve_sqlite_path,
    save_config,
    test_database,
)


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

    def test_resolve_sqlite_creates_parent(self):
        with tempfile.TemporaryDirectory() as td:
            config_dir = Path(td) / "configs"
            config_dir.mkdir()
            out = resolve_sqlite_path({"driver": "sqlite", "sqlite_path": "data/sub/x.db"}, config_dir)
            self.assertTrue(Path(out["sqlite_path"]).parent.exists())


if __name__ == "__main__":
    unittest.main()