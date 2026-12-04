import unittest

from bsconsole.line_test import HopId, LineTestMode, new_run, parse_line_test_mode


class TestLineTest(unittest.TestCase):
    def test_required_hops(self):
        run = new_run(1)
        run.set_hop(HopId.VEGA_WS, True)
        run.set_hop(HopId.GATEWAY, True)
        run.set_hop(HopId.NSU_SH2, True)
        run.set_hop(HopId.CONC_SH2, True)
        run.set_hop(HopId.DOWNLINK, True)
        self.assertTrue(run.ok)
        run.set_hop(HopId.DOWNLINK, False)
        self.assertFalse(run.ok)

    def test_reverse_mode(self):
        run = new_run(1, LineTestMode.REVERSE)
        run.set_hop(HopId.VEGA_WS, True)
        run.set_hop(HopId.GATEWAY, True)
        run.set_hop(HopId.NSU_SH2, True)
        run.set_hop(HopId.CONC_SH2, True)
        run.set_hop(HopId.DOWNLINK_NSU, True)
        self.assertTrue(run.ok)
        summary = run.summary()
        self.assertEqual(summary["mode"], "reverse")
        hops = [h["hop"] for h in summary["hops"]]
        self.assertIn("forward_nsu", hops)

    def test_parse_mode(self):
        self.assertEqual(parse_line_test_mode("both"), LineTestMode.BOTH)
        self.assertEqual(parse_line_test_mode(None), LineTestMode.FORWARD)


if __name__ == "__main__":
    unittest.main()