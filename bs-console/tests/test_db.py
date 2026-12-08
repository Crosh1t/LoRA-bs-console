import unittest

from bsconsole.db import Database, DatabaseError, assert_mysql_password_latin1, mysql_password_latin1_ok


class TestDatabase(unittest.TestCase):
    def setUp(self):
        self.db = Database({"driver": "sqlite", "sqlite_path": ":memory:"})

    def test_memory_driver_alias(self):
        db = Database({"driver": "memory"})
        try:
            self.assertEqual(len(db.list_channels()), 1)
        finally:
            db.close()

    def tearDown(self):
        self.db.close()

    def test_channels_seed(self):
        chs = self.db.list_channels()
        self.assertEqual(len(chs), 1)
        self.assertEqual(chs[0].id, 1)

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

    def test_mysql_password_latin1(self):
        self.assertFalse(mysql_password_latin1_ok("ЗАМЕНИТЕ"))
        self.assertTrue(mysql_password_latin1_ok("secret"))
        with self.assertRaises(DatabaseError):
            assert_mysql_password_latin1("пароль")

    def test_bidirectional_directions_and_autosend_target(self):
        self.db.upsert_channel({
            "id": 1,
            "name": "B",
            "nsu_dev_eui": "CC",
            "conc_dev_eui": "DD",
            "enabled": True,
            "autosend_target": "both",
        })
        ch = self.db.get_channel(1)
        self.assertEqual(ch.autosend_target, "both")
        for direction in ("conc_in", "nsu_out"):
            self.db.insert_message(
                channel_id=1, direction=direction, dev_eui="DD", payload_hex="aa",
                payload_len=1, is_test=0, rssi=None, snr=None, gateway_id=None, fcnt=None, related_id=None,
            )
        self.assertEqual(len(self.db.recent_messages(1)), 2)


if __name__ == "__main__":
    unittest.main()