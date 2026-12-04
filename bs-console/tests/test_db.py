import unittest

from bsconsole.db import Database


class TestDatabase(unittest.TestCase):
    def setUp(self):
        self.db = Database({"driver": "sqlite", "sqlite_path": ":memory:"})

    def tearDown(self):
        self.db.close()

    def test_channels_seed(self):
        chs = self.db.list_channels()
        self.assertEqual(len(chs), 4)

    def test_insert_message(self):
        self.db.upsert_channel({
            "id": 1, "name": "T", "nsu_dev_eui": "AA", "conc_dev_eui": "BB", "enabled": True,
        })
        mid = self.db.insert_message(
            channel_id=1, direction="nsu_in", dev_eui="AA", payload_hex="bc01",
            payload_len=2, is_test=0, rssi=None, snr=None, gateway_id=None, fcnt=None, related_id=None,
        )
        self.assertEqual(mid, 1)
        self.assertEqual(len(self.db.recent_messages(1)), 1)


if __name__ == "__main__":
    unittest.main()