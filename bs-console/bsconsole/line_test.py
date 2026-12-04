"""Логика теста линии по цепочке НСУ→SH-2→БС→SH-2→концентратор."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional

from .service_frame import new_test_token


class HopId(str, Enum):
    VEGA_WS = "vega_ws"
    GATEWAY = "gateway"
    NSU_SH2 = "nsu_sh2"
    CONC_SH2 = "conc_sh2"
    DOWNLINK = "downlink_conc"
    UPLINK_LOOP = "uplink_nsu"
    DB_STORE = "db_store"
    FORWARD = "forward_conc"


HOP_LABELS = {
    HopId.VEGA_WS: "WebSocket Vega Server",
    HopId.GATEWAY: "БС-2.2 (шлюз в сети)",
    HopId.NSU_SH2: "SH-2 со стороны НСУ (онлайн)",
    HopId.CONC_SH2: "SH-2 со стороны концентратора (онлайн)",
    HopId.DOWNLINK: "Downlink на SH-2 концентратора",
    HopId.UPLINK_LOOP: "Uplink с SH-2 НСУ (ответ по цепочке)",
    HopId.DB_STORE: "Запись в MySQL",
    HopId.FORWARD: "Пересылка на SH-2 концентратора",
}

CHAIN_ORDER = [
    HopId.VEGA_WS,
    HopId.GATEWAY,
    HopId.NSU_SH2,
    HopId.CONC_SH2,
    HopId.DOWNLINK,
    HopId.UPLINK_LOOP,
    HopId.DB_STORE,
    HopId.FORWARD,
]


@dataclass
class HopResult:
    hop: HopId
    ok: bool
    detail: str = ""
    at_ms: int = 0

    def to_dict(self) -> dict:
        return {
            "hop": self.hop.value,
            "label": HOP_LABELS[self.hop],
            "ok": self.ok,
            "detail": self.detail,
            "at_ms": self.at_ms,
        }


@dataclass
class LineTestRun:
    channel_id: int
    token: str
    started_ms: int
    finished_ms: Optional[int] = None
    hops: Dict[HopId, HopResult] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        required = {HopId.VEGA_WS, HopId.GATEWAY, HopId.NSU_SH2, HopId.CONC_SH2, HopId.DOWNLINK}
        return all(self.hops.get(h) and self.hops[h].ok for h in required)

    def set_hop(self, hop: HopId, ok: bool, detail: str = "") -> None:
        self.hops[hop] = HopResult(hop, ok, detail, int(time.time() * 1000))

    def summary(self) -> dict:
        return {
            "channel_id": self.channel_id,
            "token": self.token,
            "started_ms": self.started_ms,
            "finished_ms": self.finished_ms,
            "ok": self.ok,
            "hops": [self.hops[h].to_dict() if h in self.hops else {"hop": h.value, "label": HOP_LABELS[h], "ok": False, "detail": "не выполнено", "at_ms": 0}
                     for h in CHAIN_ORDER],
        }


def new_run(channel_id: int) -> LineTestRun:
    return LineTestRun(channel_id, new_test_token(), int(time.time() * 1000))