import unittest

from bsconsole.service_frame import make_line_test, parse


class TestServiceFrame(unittest.TestCase):
    def test_roundtrip(self):
        raw = make_line_test(1, 7, token="abcd1234efgh5678")
        fr, st = parse(raw)
        self.assertEqual(st, "ok")
        assert fr is not None
        self.assertEqual(fr.channel_id, 1)
        self.assertEqual(fr.seq, 7)
        self.assertEqual(fr.token, "abcd1234efgh5678")

    def test_reject_garbage(self):
        fr, st = parse(b"\x00\x01")
        self.assertIsNone(fr)

    def test_reject_non_pilot_channel(self):
        raw = make_line_test(2, 1)
        fr, st = parse(raw)
        self.assertIsNone(fr)
        self.assertIn("недопустимый", st)


if __name__ == "__main__":
    unittest.main()