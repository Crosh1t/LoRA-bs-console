import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from bsconsole.app import BsConsoleApp
from bsconsole.db import Database
from bsconsole.service_frame import make_line_test


class TestBidirectionalApp(unittest.TestCase):
    def setUp(self):
        self.db = Database({"driver": "sqlite", "sqlite_path": ":memory:"})
        self.db.upsert_channel({
            "id": 1,
            "name": "T",
            "nsu_dev_eui": "0000000000000001",
            "conc_dev_eui": "0000000000000011",
            "enabled": True,
        })
        cfg = {
            "title": "test",
            "server": {"url": "ws://127.0.0.1:9/", "login": "x", "password": "y"},
        }
        with patch("bsconsole.app.make_server_transport") as mst:
            self.transport = MagicMock()
            self.transport.connected.is_set.return_value = True
            self.transport.send = AsyncMock(return_value=True)
            self.transport.last_error = None
            mst.return_value = self.transport
            self.app = BsConsoleApp(cfg, self.db)
        self.app.server_ok = True
        self.app.gateway_online = True

    def tearDown(self):
        self.db.close()

    def _run(self, coro):
        return asyncio.get_event_loop().run_until_complete(coro)

    def test_conc_uplink_forwards_to_nsu(self):
        from bsconsole.vega_bridge import UplinkMeta

        payload = b"\x04\x0dhello\xff"
        meta = UplinkMeta(rssi=-90, snr=5.0, gateway="gw1", fcnt=1)
        self.app.sh2.feed = MagicMock(return_value=(b"hello", "ok"))
        self._run(self.app._handle_uplink("0000000000000011", payload, meta))
        dirs = [m["direction"] for m in self.db.recent_messages(1)]
        self.assertIn("conc_in", dirs)
        self.assertIn("nsu_out", dirs)
        self.transport.send.assert_called()

    def test_conc_service_frame_not_forwarded(self):
        from bsconsole.vega_bridge import UplinkMeta

        frame = make_line_test(1, 1, "token1234567890ab")
        self.app.sh2.feed = MagicMock(return_value=(frame, "ok"))
        meta = UplinkMeta(rssi=-90, snr=5.0, gateway="gw1", fcnt=2)
        self._run(self.app._handle_uplink("0000000000000011", frame, meta))
        msgs = self.db.recent_messages(1)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["direction"], "service_in")
        self.transport.send.assert_not_called()

    def test_reverse_line_test_downlink_nsu(self):
        summary = self._run(self.app.run_line_test(1, "reverse"))
        self.assertEqual(summary["mode"], "reverse")
        hop_codes = [h["hop"] for h in summary["hops"]]
        self.assertIn("downlink_nsu", hop_codes)
        dirs = [m["direction"] for m in self.db.recent_messages(1)]
        self.assertIn("nsu_out", dirs)


if __name__ == "__main__":
    unittest.main()