"""Служебные и тестовые кадры поверх прозрачного RS-485 (после разборки SH-2 0x0D)."""
from __future__ import annotations

import struct
import time
import uuid
from dataclasses import dataclass
from typing import Optional, Tuple

MAGIC = b"\xbc\x01"
DEFAULT_CHANNEL_ID = 1
TYPE_LINE_TEST = 0x01
TYPE_SERVICE = 0x02


@dataclass
class ServiceFrame:
    frame_type: int
    channel_id: int
    seq: int
    payload: bytes

    def pack(self) -> bytes:
        return MAGIC + struct.pack("<BBI", self.frame_type, self.channel_id, self.seq) + self.payload

    @property
    def token(self) -> str:
        if len(self.payload) >= 16:
            try:
                return self.payload[:16].decode("ascii")
            except UnicodeDecodeError:
                pass
        return self.payload.hex()


def new_test_token() -> str:
    return uuid.uuid4().hex[:16]


def make_line_test(channel_id: int, seq: int, token: Optional[str] = None) -> bytes:
    tok = (token or new_test_token()).encode("ascii")
    body = tok + struct.pack("<d", time.time())
    return ServiceFrame(TYPE_LINE_TEST, channel_id, seq, body).pack()


def make_service(channel_id: int, seq: int, note: bytes = b"ping") -> bytes:
    return ServiceFrame(TYPE_SERVICE, channel_id, seq, note).pack()


def parse(data: bytes) -> Tuple[Optional[ServiceFrame], str]:
    if len(data) < 10:
        return None, "слишком короткий кадр"
    if data[:2] != MAGIC:
        return None, "не служебный кадр BSConsole"
    ft, ch, seq = struct.unpack_from("<BBI", data, 2)
    if ch != DEFAULT_CHANNEL_ID:
        return None, f"недопустимый номер канала {ch} (ожидается {DEFAULT_CHANNEL_ID})"
    return ServiceFrame(ft, ch, seq, data[8:]), "ok"


def is_line_test(data: bytes) -> bool:
    fr, st = parse(data)
    return fr is not None and st == "ok" and fr.frame_type == TYPE_LINE_TEST