import unittest

from bsconsole.line_test import HopId, new_run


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


if __name__ == "__main__":
    unittest.main()