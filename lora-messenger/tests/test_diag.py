"""Проверка конфигов, текстов ошибок и утилиты диагностики (на симуляторе)."""
import argparse
import asyncio
import contextlib
import io
import os
import unittest

from loramsg import diag
from loramsg.checks import (check_client_config, check_host_config, explain_serial_error, load_config)
from loramsg.demo import build_configs
from loramsg.sim import SimNetwork

CONFIGS = os.path.join(os.path.dirname(__file__), "..", "configs")


class ConfigChecks(unittest.TestCase):
    def test_example_host_config_requires_real_values(self):
        errors, _ = check_host_config(load_config(os.path.join(CONFIGS, "host.json")))
        text = "\n".join(errors)
        self.assertIn("password", text)
        self.assertIn("заглушка", text)
        errors, _ = check_host_config(load_config(os.path.join(CONFIGS, "host-4clients.json")))
        self.assertEqual(sum("заглушка" in e for e in errors), 4)

    def test_sim_configs_are_valid(self):
        errors, _ = check_host_config(load_config(os.path.join(CONFIGS, "host-sim.json")))
        self.assertEqual(errors, [])
        errors, _ = check_client_config(load_config(os.path.join(CONFIGS, "client1.json")))
        self.assertEqual(errors, [])

    def test_bad_values(self):
        errors, _ = check_host_config({"server": {"type": "vega", "url": "127.0.0.1:8002", "login": "m",
                                                  "password": "p"},
                                       "clients": [{"id": 5, "dev_eui": "12"}, {"id": 5, "dev_eui": "12"}]})
        text = "\n".join(errors)
        self.assertIn("ws://", text)
        self.assertIn("1..4", text)
        self.assertIn("16 шестнадцатеричных", text)
        self.assertIn("повторяется", text)
        errors, _ = check_client_config({"id": 0, "serial": {"url": ""}})
        self.assertEqual(len(errors), 2)

    def test_serial_error_texts(self):
        busy = OSError("could not open port 'COM3': PermissionError(13, 'Отказано в доступе.', None, 5)")
        self.assertIn("занят", explain_serial_error(busy, "COM3"))
        missing = OSError("could not open port 'COM9': FileNotFoundError(2, 'Не удается найти указанный файл.')")
        self.assertIn("не найден", explain_serial_error(missing, "COM9"))
        self.assertIn("отклонено", explain_serial_error(ConnectionRefusedError(111, "Connection refused"),
                                                        "socket://192.168.1.200:8000"))


class DiagServerOnSimulator(unittest.TestCase):
    def test_raw_round_trip(self):
        out = asyncio.run(self._run())
        self.assertIn("БС 98F07BFFFEA75558: в сети", out)
        self.assertIn("3933363845366601", out)
        self.assertIn("downlink поставлен", out)
        self.assertIn("ответ устройства из RS-485: 4f 4b", out)

    async def _run(self) -> str:
        sim_cfg, _host, _clients = build_configs(loss=0.0, dr=5, rx2_dr=5, time_scale=0.02, ws_port=19300,
                                                 rs485_base=19310, web_base=19320, mode="poll", seed=1)
        net = SimNetwork(sim_cfg)
        runner = await net.start()
        reader, writer = await asyncio.open_connection("127.0.0.1", 19310)

        async def device():
            data = await reader.read(64)
            if data == b"Hi":
                writer.write(b"OK")
                await writer.drain()

        dev_task = asyncio.create_task(device())
        args = argparse.Namespace(config=None, url="ws://127.0.0.1:19300/", login="root", password="123",
                                  client=None, dev="3933363845366601", send_text="Hi", send_hex=None, listen=2.0)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = await diag._server(args)
        dev_task.cancel()
        writer.close()
        await runner.cleanup()
        self.assertEqual(rc, 0, buf.getvalue())
        return buf.getvalue()


if __name__ == "__main__":
    unittest.main()
