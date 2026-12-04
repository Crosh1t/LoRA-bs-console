"""Канальный уровень одной пары «хост ↔ абонент»: очередь, фрагментация, ACK, повторы."""
from __future__ import annotations

import itertools
import struct
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Callable, Deque, Dict, List, Optional, Set, Tuple

from .protocol import (BROADCAST, FLAG_MORE, FRAME_OVERHEAD, FT, Frame, decode_text,
                       encode_text, split_payload)

_uid = itertools.count(1)


@dataclass
class OutMsg:
    src: int
    dst: int
    text: str
    chunks: List[bytes]
    msg_id: int = 0
    uid: str = field(default_factory=lambda: f"m{next(_uid)}")
    created: float = field(default_factory=time.time)
    acked: Set[int] = field(default_factory=set)
    sent_at: Dict[int, float] = field(default_factory=dict)
    sends: int = 0
    status: str = "queued"     # queued | sending | relayed | delivered | sent | failed
    meta: dict = field(default_factory=dict)

    @property
    def total(self) -> int:
        return len(self.chunks)

    @property
    def complete(self) -> bool:
        return len(self.acked) == self.total


@dataclass
class InMsg:
    src: int
    dst: int
    msg_id: int
    total: int
    parts: Dict[int, bytes] = field(default_factory=dict)

    def mask(self) -> int:
        m = 0
        for i in self.parts:
            m |= 1 << i
        return m


@dataclass
class LinkEvent:
    kind: str           # message | status | receipt | alive | more
    data: dict


class Link:
    """Состояние обмена с одним удалённым узлом.

    Правила:
      * получатель отвечает ACK с накопительной маской на каждый принятый DATA-кадр;
      * неподтверждённый фрагмент повторяется через retry_timeout, после max_sends попыток
        сообщение помечается failed;
      * дубликаты распознаются по (src, msg_id) и повторно подтверждаются.
    """

    def __init__(self, local_id: int, peer_id: int, mtu: int, retry_timeout: float = 20.0,
                 max_sends: int = 6, clock: Callable[[], float] = time.monotonic) -> None:
        self.local_id = local_id
        self.peer_id = peer_id
        self.mtu = mtu
        self.retry_timeout = retry_timeout
        self.max_sends = max_sends
        self.clock = clock
        self.out: Deque[OutMsg] = deque()
        self.acks: "OrderedDict[tuple, Frame]" = OrderedDict()
        self.receipts: "OrderedDict[Tuple[int, int], list]" = OrderedDict()  # key -> [кадр, отправлен, попыток]
        self.rx: Dict[Tuple[int, int], InMsg] = {}
        self.done: "OrderedDict[Tuple[int, int], Tuple[float, int, int]]" = OrderedDict()
        self._next_id = 0
        self.peer_more = False

    # ------------------------------------------------------------ отправка
    @property
    def chunk_size(self) -> int:
        return self.mtu - FRAME_OVERHEAD

    def enqueue(self, text: str, src: int, dst: int, meta: Optional[dict] = None) -> OutMsg:
        chunks = split_payload(encode_text(text), self.chunk_size)
        msg = OutMsg(src=src, dst=dst, text=text, chunks=chunks, msg_id=self._next_id, meta=meta or {})
        self._next_id = (self._next_id + 1) & 0xFF
        self.out.append(msg)
        return msg

    def enqueue_receipt(self, final_dst: int, origin: int, orig_msg_id: int, ok: bool) -> None:
        f = Frame(FT.RECEIPT, src=final_dst, dst=origin, msg_id=orig_msg_id, payload=bytes([1 if ok else 0]))
        self.receipts[(final_dst, orig_msg_id)] = [f, None, 0]

    def _pending_receipt(self, now: float):
        for key, item in list(self.receipts.items()):
            if item[2] >= self.max_sends:
                del self.receipts[key]
                continue
            if item[1] is None or now - item[1] >= self.retry_timeout:
                return key
        return None

    def _pending_fragment(self, msg: OutMsg, now: float) -> Optional[int]:
        for i in range(msg.total):
            if i in msg.acked:
                continue
            t = msg.sent_at.get(i)
            if t is None or now - t >= self.retry_timeout:
                return i
        return None

    def next_retry_at(self) -> Optional[float]:
        times = [item[1] + self.retry_timeout for item in self.receipts.values() if item[1] is not None]
        if self.out:
            msg = self.out[0]
            pend = [msg.sent_at[i] + self.retry_timeout for i in range(msg.total)
                    if i not in msg.acked and i in msg.sent_at]
            times += pend if pend else [self.clock()]
        return min(times) if times else None

    def has_pending(self, now: Optional[float] = None) -> bool:
        now = self.clock() if now is None else now
        if self.acks:
            return True
        if self.out and self._pending_fragment(self.out[0], now) is not None:
            return True
        return any(i[1] is None or now - i[1] >= self.retry_timeout for i in self.receipts.values())

    def next_frame(self, now: Optional[float] = None) -> Tuple[Optional[Frame], List[LinkEvent]]:
        """Следующий кадр для передачи (ACK > DATA > RECEIPT) и события об отказах."""
        now = self.clock() if now is None else now
        events: List[LinkEvent] = []
        frame: Optional[Frame] = None
        if self.acks:
            _, frame = self.acks.popitem(last=False)
        else:
            while self.out and frame is None:
                msg = self.out[0]
                idx = self._pending_fragment(msg, now)
                if idx is None:
                    break
                if idx in msg.sent_at and msg.sends >= self.max_sends * msg.total:
                    msg.status = "failed"
                    self.out.popleft()
                    events.append(LinkEvent("status", {"msg": msg}))
                    continue
                msg.sent_at[idx] = now
                msg.sends += 1
                if msg.status == "queued":
                    msg.status = "sending"
                    events.append(LinkEvent("status", {"msg": msg}))
                frame = Frame(FT.DATA, src=msg.src, dst=msg.dst, msg_id=msg.msg_id,
                              frag_idx=idx, frag_total=msg.total, payload=msg.chunks[idx])
            if frame is None:
                key = self._pending_receipt(now)
                if key is not None:
                    item = self.receipts[key]
                    item[1], item[2] = now, item[2] + 1
                    frame = Frame(**{k: getattr(item[0], k) for k in
                                     ("type", "src", "dst", "msg_id", "payload")})
        if frame is not None and self.has_pending(now):
            frame.flags |= FLAG_MORE
        return frame, events

    # ------------------------------------------------------------ приём
    def on_frame(self, f: Frame) -> List[LinkEvent]:
        now = self.clock()
        ev: List[LinkEvent] = [LinkEvent("alive", {"more": f.more})]
        self.peer_more = f.more
        if f.type == FT.DATA:
            ev += self._on_data(f, now)
        elif f.type == FT.ACK:
            ev += self._on_ack(f)
        elif f.type == FT.RECEIPT:
            key = ("r", f.src, f.msg_id)
            self.acks.pop(key, None)
            self.acks[key] = Frame(FT.RACK, src=self.local_id, dst=self.peer_id, msg_id=f.msg_id,
                                   payload=bytes([f.src]))
            ev.append(LinkEvent("receipt", {"final_dst": f.src, "msg_id": f.msg_id,
                                            "ok": bool(f.payload[:1] == b"\x01")}))
        elif f.type == FT.RACK and f.payload:
            self.receipts.pop((f.payload[0], f.msg_id), None)
        return ev

    def _ack_for(self, src: int, msg_id: int, mask: int) -> None:
        key = (src, msg_id)
        self.acks.pop(key, None)
        self.acks[key] = Frame(FT.ACK, src=self.local_id, dst=self.peer_id, msg_id=msg_id,
                               payload=struct.pack("<H", mask))

    def _on_data(self, f: Frame, now: float) -> List[LinkEvent]:
        key = (f.src, f.msg_id)
        done = self.done.get(key)
        if done is not None and done[1] == f.frag_total and now - done[0] < 600:
            self._ack_for(f.src, f.msg_id, done[2])
            return []
        m = self.rx.get(key)
        if m is None or m.total != f.frag_total:
            m = InMsg(f.src, f.dst, f.msg_id, f.frag_total)
            self.rx[key] = m
        m.parts[f.frag_idx] = f.payload
        mask = m.mask()
        self._ack_for(f.src, f.msg_id, mask)
        if len(m.parts) < m.total:
            return []
        del self.rx[key]
        self.done[key] = (now, m.total, mask)
        while len(self.done) > 512:
            self.done.popitem(last=False)
        body = b"".join(m.parts[i] for i in range(m.total))
        try:
            text = decode_text(body)
        except Exception as exc:  # повреждённое тело — не роняем приложение
            text = f"<не удалось декодировать: {exc}>"
        return [LinkEvent("message", {"src": f.src, "dst": f.dst, "msg_id": f.msg_id, "text": text,
                                      "bytes": len(body), "fragments": m.total})]

    def _on_ack(self, f: Frame) -> List[LinkEvent]:
        if len(f.payload) < 2:
            return []
        mask = struct.unpack("<H", f.payload[:2])[0]
        for msg in list(self.out):
            if msg.msg_id != f.msg_id:
                continue
            for i in range(msg.total):
                if mask & (1 << i):
                    msg.acked.add(i)
            if msg.complete:
                self.out.remove(msg)
                if msg.dst == BROADCAST:
                    msg.status = "sent"
                elif msg.dst == self.peer_id:
                    msg.status = "delivered"
                else:
                    msg.status = "relayed"
                return [LinkEvent("status", {"msg": msg})]
            return [LinkEvent("progress", {"msg": msg})]
        return []
