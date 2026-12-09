import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from bsconsole.app import BsConsoleApp
from bsconsole.db import Database
from bsconsole.line_test import HopId, LineTestMode, new_run
from bsconsole.service_frame import make_line_test


class TestBenchLineTest(unittest.TestCase):
    def setUp(self):
        self.db = Database({"driver": "sqlite", "sqlite_path": ":memory:"})
        self.db.upsert_channel({
            "id": 1,
            "name": "bench",
            "nsu_dev_eui": "0000000000000001",
            "conc_dev_eui": "0000000000000011",
            "enabled": True,
        })
        cfg = {
            "title": "bench",
            "bench_mode": True,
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
        self.assertTrue(self.app.bench_mode)

    def tearDown(self):
        self.db.close()

    def _run(self, coro):
        return asyncio.get_event_loop().run_until_complete(coro)

    def test_forward_bench_accepts_conc_echo(self):
        run = new_run(1, LineTestMode.FORWARD, bench_mode=True)
        self.app._test_by_channel[1] = run
        self.app._pending_tests[run.token] = run
        from bsconsole.vega_bridge import UplinkMeta

        frame = make_line_test(1, 0, run.token)
        self.app.sh2.feed = MagicMock(return_value=(frame, "ok"))
        meta = UplinkMeta(rssi=-90, snr=5.0, gateway="gw1", fcnt=1)
        self._run(self.app._handle_uplink("0000000000000011", frame, meta))
        hop = run.hops.get(HopId.UPLINK_LOOP)
        self.assertIsNotNone(hop)
        self.assertTrue(hop.ok)
        self.assertIn("конц", hop.detail)

    def test_reverse_bench_accepts_nsu_echo(self):
        run = new_run(1, LineTestMode.REVERSE, bench_mode=True)
        self.app._test_by_channel[1] = run
        self.app._pending_tests[run.token] = run
        from bsconsole.vega_bridge import UplinkMeta

        frame = make_line_test(1, 0, run.token)
        self.app.sh2.feed = MagicMock(return_value=(frame, "ok"))
        meta = UplinkMeta(rssi=-90, snr=5.0, gateway="gw1", fcnt=2)
        self._run(self.app._handle_uplink("0000000000000001", frame, meta))
        hop = run.hops.get(HopId.UPLINK_LOOP_REV)
        self.assertIsNotNone(hop)
        self.assertTrue(hop.ok)
        self.assertIn("НСУ", hop.detail)

    def test_production_forward_still_expects_nsu_only(self):
        run = new_run(1, LineTestMode.FORWARD, bench_mode=False)
        self.app._test_by_channel[1] = run
        self.app._pending_tests[run.token] = run
        from bsconsole.vega_bridge import UplinkMeta

        frame = make_line_test(1, 0, run.token)
        self.app.sh2.feed = MagicMock(return_value=(frame, "ok"))
        meta = UplinkMeta(rssi=-90, snr=5.0, gateway="gw1", fcnt=3)
        self._run(self.app._handle_uplink("0000000000000011", frame, meta))
        self.assertNotIn(HopId.UPLINK_LOOP, run.hops)

    def test_raw_text_relay_bidir(self):
        from bsconsole.vega_bridge import UplinkMeta

        self.app.sh2.feed = MagicMock(return_value=(b"hello-bench", "ok"))
        meta = UplinkMeta(rssi=-90, snr=5.0, gateway="gw1", fcnt=4)
        self._run(self.app._handle_uplink("0000000000000001", b"x", meta))
        dirs = [m["direction"] for m in self.db.recent_messages(1)]
        self.assertIn("nsu_in", dirs)
        self.assertIn("conc_out", dirs)
        self.transport.send.assert_called()

    def test_bench_summary_labels(self):
        run = new_run(1, bench_mode=True)
        run.set_hop(HopId.UPLINK_LOOP, True)
        labels = [h["label"] for h in run.summary()["hops"]]
        self.assertTrue(any("стенд" in lb for lb in labels))


if __name__ == "__main__":
    unittest.main()