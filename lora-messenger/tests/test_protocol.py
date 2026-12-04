import random
import struct
import unittest

from loramsg.lora import DutyCycle, airtime, parse_dr_string
from loramsg.protocol import (BROADCAST, FT, HOST_ID, Frame, FrameParser, Sh2Reassembler, decode_text,
                              encode_text, sh2_make_uplinks, sh2_unwrap_downlink, sh2_wrap_downlink,
                              split_payload)
from loramsg.session import Link


class FrameTests(unittest.TestCase):
    def test_roundtrip(self):
        f = Frame(FT.DATA, src=3, dst=BROADCAST, msg_id=200, frag_idx=4, frag_total=7, payload=b"hello")
        raw = f.encode()
        self.assertEqual(len(raw), 7 + 5)
        g = FrameParser().feed(raw)[0]
        self.assertEqual((g.type, g.src, g.dst, g.msg_id, g.frag_idx, g.frag_total, g.payload),
                         (FT.DATA, 3, BROADCAST, 200, 4, 7, b"hello"))

    def test_stream_with_noise_and_split(self):
        frames = [Frame(FT.DATA, 1, 0, i, 0, 1, bytes([i]) * i) for i in range(1, 6)]
        stream = b"\x00\xA7\x01garbage" + b"".join(f.encode() for f in frames) + b"\xA7"
        p = FrameParser()
        out = []
        pos = 0
        rnd = random.Random(1)
        while pos < len(stream):
            n = rnd.randint(1, 7)
            out += p.feed(stream[pos:pos + n])
            pos += n
        self.assertEqual([f.msg_id for f in out], [1, 2, 3, 4, 5])

    def test_corrupted_frame_dropped(self):
        raw = bytearray(Frame(FT.ACK, 1, 0, 9, payload=b"\x01\x00").encode())
        raw[5] ^= 0xFF
        good = Frame(FT.IDLE, 2, 0).encode()
        p = FrameParser()
        out = p.feed(bytes(raw) + good)
        self.assertEqual([f.type for f in out], [FT.IDLE])
        self.assertGreaterEqual(p.crc_errors, 1)


class TextTests(unittest.TestCase):
    def test_cyrillic_uses_cp1251(self):
        t = "Привет, база! Как связь?"
        body = encode_text(t)
        self.assertLess(len(body), len(t.encode("utf-8")))
        self.assertEqual(decode_text(body), t)

    def test_emoji_and_long(self):
        for t in ["ok 👍", "Длинный текст " * 30, "a"]:
            self.assertEqual(decode_text(encode_text(t)), t)

    def test_split_limit(self):
        self.assertEqual(len(split_payload(b"x" * 100, 32)), 4)
        with self.assertRaises(ValueError):
            split_payload(b"x" * (17 * 32), 32)


class Sh2Tests(unittest.TestCase):
    def test_downlink_wrap(self):
        self.assertEqual(sh2_unwrap_downlink(sh2_wrap_downlink(b"abc")), b"abc")
        self.assertEqual(sh2_wrap_downlink(b"\x01")[0], 0x04)

    def test_uplink_reassembly(self):
        data = bytes(range(100))
        pkts = sh2_make_uplinks(data)
        self.assertEqual(len(pkts), 3)
        self.assertEqual(pkts[0][0], 0x0D)
        self.assertEqual(struct.unpack_from("<H", pkts[0], 2)[0], 100)
        r = Sh2Reassembler()
        self.assertIsNone(r.feed("E", pkts[0])[0])
        self.assertIsNone(r.feed("E", pkts[1])[0])
        self.assertEqual(r.feed("E", pkts[2])[0], data)

    def test_timestamped_and_service_packets(self):
        r = Sh2Reassembler()
        pkt = bytes([0x05]) + struct.pack("<I", 1_700_000_000) + struct.pack("<BHBBB", 0, 3, 3, 0, 1) + b"xyz"
        self.assertEqual(r.feed("E", pkt)[0], b"xyz")
        self.assertIsNone(r.feed("E", bytes([0x0A]) + b"\x00" * 20)[0])


class LoraTests(unittest.TestCase):
    def test_airtime_reference(self):
        # Эталон (калькулятор Semtech/TTN): пустой LoRaWAN-кадр 13 Б: SF7 — 46,3 мс; SF12 — 1155,1 мс
        self.assertAlmostEqual(airtime(0, 7), 0.0463, places=3)
        self.assertAlmostEqual(airtime(0, 12), 1.1551, places=3)

    def test_parse_dr(self):
        self.assertEqual(parse_dr_string("SF12 BW125 4/5"), (12, 125000))

    def test_duty_cycle(self):
        now = [0.0]
        d = DutyCycle(0.1, clock=lambda: now[0])
        d.register(1.0)
        self.assertAlmostEqual(d.wait_time(), 10.0)
        now[0] = 4.0
        self.assertAlmostEqual(d.wait_time(), 6.0)


class LinkTests(unittest.TestCase):
    def test_fragmented_exchange_with_loss(self):
        now = [0.0]
        clk = lambda: now[0]  # noqa: E731
        a = Link(HOST_ID, 2, mtu=20, retry_timeout=5, clock=clk)
        b = Link(2, HOST_ID, mtu=20, retry_timeout=5, clock=clk)
        text = "Сообщение, которое не помещается в один кадр LoRaWAN " * 2
        msg = a.enqueue(text, HOST_ID, 2)
        self.assertGreater(msg.total, 3)
        got = []
        rnd = random.Random(7)
        for _ in range(200):
            now[0] += 1
            f, _ = a.next_frame()
            if f and rnd.random() > 0.3:
                for ev in b.on_frame(f):
                    if ev.kind == "message":
                        got.append(ev.data["text"])
            r, _ = b.next_frame()
            if r and rnd.random() > 0.3:
                a.on_frame(r)
            if msg.status == "delivered":
                break
        self.assertEqual(got, [text])
        self.assertEqual(msg.status, "delivered")

    def test_gives_up(self):
        now = [0.0]
        a = Link(HOST_ID, 1, mtu=48, retry_timeout=1, max_sends=3, clock=lambda: now[0])
        msg = a.enqueue("x", HOST_ID, 1)
        for _ in range(10):
            now[0] += 2
            a.next_frame()
        self.assertEqual(msg.status, "failed")


if __name__ == "__main__":
    unittest.main()
