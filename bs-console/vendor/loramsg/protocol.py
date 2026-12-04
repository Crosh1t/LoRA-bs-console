"""Прикладной протокол мессенджера поверх прозрачного радиоканала Вега SH-2.

Кадр (одинаковый в обе стороны, передаётся «как есть» через RS-485):

    0     1     2            3                4       5                 6..N-2   N-1
    MAGIC LEN   TYPE|FLAGS   SRC<<4 | DST     MSG_ID  FRAG_IDX<<4|TOT-1  PAYLOAD  CRC8

LEN — длина от байта TYPE до конца PAYLOAD (без MAGIC, LEN и CRC).
Накладные расходы — 7 байт на кадр.

Адресация: 0 — хост, 1..4 — удалённые абоненты, 0xF — всем.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Dict, List, Optional, Tuple

MAGIC = 0xA7
FRAME_OVERHEAD = 7
MAX_FRAGMENTS = 16

HOST_ID = 0
BROADCAST = 0xF
MAX_CLIENTS = 4
CLIENT_IDS = tuple(range(1, MAX_CLIENTS + 1))


class FT(IntEnum):
    DATA = 1      # фрагмент сообщения
    ACK = 2       # подтверждение: payload = битовая маска принятых фрагментов (uint16 LE)
    POLL = 3      # опрос хостом абонента («можешь говорить»)
    RECEIPT = 4   # квитанция конечной доставки: payload[0] = 1 доставлено / 0 не доставлено
    IDLE = 5      # ответ абонента на опрос, если передавать нечего
    RACK = 6      # подтверждение квитанции: msg_id = исходный id, payload[0] = конечный получатель


FLAG_MORE = 0x10  # у отправителя в очереди есть ещё кадры

# Первый байт тела сообщения — способ кодирования текста
ENC_UTF8 = 0x00
ENC_CP1251 = 0x01
ENC_DEFLATE = 0x80


def crc8(data: bytes, poly: int = 0x07, init: int = 0x00) -> int:
    crc = init
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ poly) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


@dataclass
class Frame:
    type: int
    src: int
    dst: int
    msg_id: int = 0
    frag_idx: int = 0
    frag_total: int = 1
    payload: bytes = b""
    flags: int = 0

    def encode(self) -> bytes:
        if not (0 <= self.src <= 0xF and 0 <= self.dst <= 0xF):
            raise ValueError("адрес вне диапазона 0..15")
        if not (1 <= self.frag_total <= MAX_FRAGMENTS and 0 <= self.frag_idx < self.frag_total):
            raise ValueError("неверная нумерация фрагментов")
        body = bytes([
            (self.type & 0x0F) | (self.flags & 0xF0),
            (self.src << 4) | self.dst,
            self.msg_id & 0xFF,
            (self.frag_idx << 4) | (self.frag_total - 1),
        ]) + self.payload
        if len(body) > 250:
            raise ValueError("кадр слишком длинный")
        head = bytes([MAGIC, len(body)]) + body
        return head + bytes([crc8(head)])

    @property
    def more(self) -> bool:
        return bool(self.flags & FLAG_MORE)

    def short(self) -> str:
        name = FT(self.type).name if self.type in FT._value2member_map_ else f"T{self.type}"
        extra = f" frag {self.frag_idx + 1}/{self.frag_total}" if self.type == FT.DATA else ""
        if self.type == FT.ACK and len(self.payload) >= 2:
            extra = f" mask={struct.unpack('<H', self.payload[:2])[0]:016b}"
        more = " +MORE" if self.more else ""
        return f"{name} {self.src}->{self.dst} id={self.msg_id}{extra} ({len(self.encode())} B){more}"


class FrameParser:
    """Потоковый разборщик: байты из COM-порта/TCP могут приходить кусками или слипаться."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.crc_errors = 0

    def feed(self, data: bytes) -> List[Frame]:
        self.buf += data
        frames: List[Frame] = []
        while True:
            start = self.buf.find(bytes([MAGIC]))
            if start < 0:
                self.buf.clear()
                break
            if start:
                del self.buf[:start]
            if len(self.buf) < 2:
                break
            ln = self.buf[1]
            if ln < 4:
                del self.buf[0]
                continue
            need = 2 + ln + 1
            if len(self.buf) < need:
                break
            raw = bytes(self.buf[:need])
            if crc8(raw[:-1]) != raw[-1]:
                self.crc_errors += 1
                del self.buf[0]
                continue
            del self.buf[:need]
            frames.append(decode_body(raw[2:-1]))
        return frames


def decode_body(body: bytes) -> Frame:
    tf, addr, msg_id, frag = body[0], body[1], body[2], body[3]
    return Frame(
        type=tf & 0x0F, flags=tf & 0xF0, src=addr >> 4, dst=addr & 0x0F,
        msg_id=msg_id, frag_idx=frag >> 4, frag_total=(frag & 0x0F) + 1, payload=bytes(body[4:]),
    )


def decode_frame(raw: bytes) -> Optional[Frame]:
    frames = FrameParser().feed(raw)
    return frames[0] if frames else None


# ---------------------------------------------------------------- текст сообщений

def encode_text(text: str) -> bytes:
    """Кодирует текст максимально компактно: CP1251 вдвое короче UTF-8 для кириллицы,
    deflate включается, только если реально уменьшает размер."""
    variants = []
    raw_utf8 = text.encode("utf-8")
    variants.append(bytes([ENC_UTF8]) + raw_utf8)
    try:
        raw_cp = text.encode("cp1251")
        variants.append(bytes([ENC_CP1251]) + raw_cp)
    except UnicodeEncodeError:
        raw_cp = None
    for enc, raw in ((ENC_UTF8, raw_utf8), (ENC_CP1251, raw_cp)):
        if raw is None or len(raw) < 24:
            continue
        comp = zlib.compressobj(9, zlib.DEFLATED, -15)
        packed = comp.compress(raw) + comp.flush()
        variants.append(bytes([enc | ENC_DEFLATE]) + packed)
    return min(variants, key=len)


def decode_text(body: bytes) -> str:
    if not body:
        return ""
    enc, data = body[0], body[1:]
    if enc & ENC_DEFLATE:
        data = zlib.decompress(data, -15)
    codec = "cp1251" if (enc & 0x7F) == ENC_CP1251 else "utf-8"
    return data.decode(codec, errors="replace")


def split_payload(body: bytes, max_chunk: int) -> List[bytes]:
    if max_chunk < 1:
        raise ValueError("MTU слишком мал")
    chunks = [body[i:i + max_chunk] for i in range(0, len(body), max_chunk)] or [b""]
    if len(chunks) > MAX_FRAGMENTS:
        raise ValueError(
            f"сообщение слишком длинное: {len(body)} Б > {MAX_FRAGMENTS * max_chunk} Б "
            f"({MAX_FRAGMENTS} фрагментов по {max_chunk} Б)")
    return chunks


def max_message_bytes(mtu: int) -> int:
    return MAX_FRAGMENTS * (mtu - FRAME_OVERHEAD)


# ---------------------------------------------------------------- формат Вега SH-2

SH2_DOWN_RS485 = 0x04        # downlink, порт 2: «данные для передачи в интерфейс RS-485»
SH2_UP_TRANSPARENT = 0x0D    # uplink, порт 2: «данные от внешнего устройства» (прозрачный канал)
SH2_UP_TRANSPARENT_TS = 0x05  # то же с меткой времени
SH2_UP_NO_ANSWER = 0xAA
SH2_PORT = 2
SH2_UP_CHUNK = 39            # максимум байт данных в одном uplink-пакете 0x0D


def sh2_wrap_downlink(data: bytes) -> bytes:
    return bytes([SH2_DOWN_RS485]) + data


def sh2_unwrap_downlink(payload: bytes) -> Optional[bytes]:
    if payload and payload[0] == SH2_DOWN_RS485:
        return payload[1:]
    return None


def sh2_make_uplinks(data: bytes, chunk: int = SH2_UP_CHUNK, setting: int = 0) -> List[bytes]:
    """Как модем SH-2 упаковывает ответ внешнего устройства в uplink-пакеты типа 0x0D."""
    parts = [data[i:i + chunk] for i in range(0, len(data), chunk)] or [b""]
    out = []
    for i, p in enumerate(parts):
        out.append(struct.pack("<BBHBBB", SH2_UP_TRANSPARENT, setting, len(data), len(p), i, len(parts)) + p)
    return out


@dataclass
class _Sh2Partial:
    total_len: int
    count: int
    parts: Dict[int, bytes] = field(default_factory=dict)


class Sh2Reassembler:
    """Собирает данные RS-485 из одного или нескольких uplink-пакетов SH-2 (тип 0x0D/0x05)."""

    def __init__(self) -> None:
        self.partial: Dict[str, _Sh2Partial] = {}

    def feed(self, dev_eui: str, payload: bytes) -> Tuple[Optional[bytes], str]:
        if not payload:
            return None, "пустой пакет"
        t = payload[0]
        if t == SH2_UP_TRANSPARENT:
            hdr_fmt, off = "<BHBBB", 1
        elif t == SH2_UP_TRANSPARENT_TS:
            hdr_fmt, off = "<BHBBB", 5
        elif t == SH2_UP_NO_ANSWER:
            return None, "SH-2: нет ответа от внешнего устройства (0xAA)"
        else:
            return None, f"служебный пакет SH-2 типа 0x{t:02X} — пропущен"
        hlen = struct.calcsize(hdr_fmt)
        if len(payload) < off + hlen:
            return None, "обрезанный пакет SH-2"
        _setting, total, cur, idx, count = struct.unpack_from(hdr_fmt, payload, off)
        data = payload[off + hlen: off + hlen + cur]
        if count <= 1:
            self.partial.pop(dev_eui, None)
            return data, "ok"
        p = self.partial.get(dev_eui)
        if p is None or idx == 0 or p.total_len != total or p.count != count:
            p = _Sh2Partial(total, count)
            self.partial[dev_eui] = p
        p.parts[idx] = data
        if len(p.parts) == count:
            joined = b"".join(p.parts[i] for i in range(count))
            del self.partial[dev_eui]
            return joined, "ok"
        return None, f"часть {idx + 1}/{count}"
