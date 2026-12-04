"""Проверка сборки конфигов из формы стартовой страницы."""
import json
import tempfile
import unittest
from pathlib import Path

from loramsg.launcher import (Settings, build_client_config, build_host_config, form_from_config,
                              validate)


class LauncherConfig(unittest.TestCase):
    def test_build_host_from_form(self):
        form = {
            "title": "Диспетчер",
            "url": "ws://192.168.1.10:8002/",
            "login": "messenger",
            "password": "secret",
            "web_port": 8080,
            "clients": [
                {"id": 1, "enabled": True, "name": "ПК-1", "dev_eui": "39-33-36-38-45-36-66-01"},
                {"id": 2, "enabled": False, "name": "ПК-2", "dev_eui": "3933363845366602"},
            ],
        }
        cfg = build_host_config(form)
        self.assertEqual(cfg["server"]["url"], "ws://192.168.1.10:8002/")
        self.assertEqual(len(cfg["clients"]), 1)
        self.assertEqual(cfg["clients"][0]["dev_eui"], "3933363845366601")

    def test_build_client_com_and_snr(self):
        c1 = build_client_config({"id": 2, "link": "com", "com": "COM5", "baudrate": 9600, "names": {"2": "Склад"}})
        self.assertEqual(c1["serial"]["url"], "COM5")
        self.assertEqual(c1["id"], 2)
        c2 = build_client_config({"id": 1, "link": "snr", "snr_ip": "10.0.0.5", "snr_port": "9000"})
        self.assertEqual(c2["serial"]["url"], "socket://10.0.0.5:9000")

    def test_form_roundtrip(self):
        cfg = build_host_config({"title": "H", "url": "ws://127.0.0.1:8002/", "login": "m", "password": "p",
                                  "clients": [{"id": 1, "enabled": True, "name": "ПК-1", "dev_eui": "3933363845366601"}]})
        form = form_from_config("host", cfg)
        cfg2 = build_host_config(form, cfg)
        self.assertEqual(cfg2["clients"][0]["dev_eui"], "3933363845366601")

    def test_validate_client_rejects_empty_port(self):
        cfg = build_client_config({"id": 1, "link": "com", "com": "", "baudrate": 9600})
        errors, _ = validate("client", cfg)
        self.assertTrue(errors)

    def test_settings_atomic_write(self):
        with tempfile.TemporaryDirectory() as td:
            st = Settings(Path(td))
            cfg = build_client_config({"id": 1, "link": "com", "com": "COM3", "baudrate": 9600})
            st.save("client", cfg, autostart=True)
            self.assertTrue(st.client_path.exists())
            loaded = json.loads(st.client_path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["serial"]["url"], "COM3")
            self.assertEqual(st.state()["role"], "client")
            self.assertTrue(st.state()["autostart"])


if __name__ == "__main__":
    unittest.main()