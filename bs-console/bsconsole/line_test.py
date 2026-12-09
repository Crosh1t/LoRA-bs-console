"""Тест линии: прямой НСУ→концентратор и обратный концентратор→НСУ."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional

from .service_frame import new_test_token


class LineTestMode(str, Enum):
    FORWARD = "forward"
    REVERSE = "reverse"
    BOTH = "both"


class HopId(str, Enum):
    VEGA_WS = "vega_ws"
    GATEWAY = "gateway"
    NSU_SH2 = "nsu_sh2"
    CONC_SH2 = "conc_sh2"
    DOWNLINK = "downlink_conc"
    UPLINK_LOOP = "uplink_nsu"
    DB_STORE = "db_store"
    FORWARD = "forward_conc"
    CONC_IN = "conc_in"
    FORWARD_NSU = "forward_nsu"
    DOWNLINK_NSU = "downlink_nsu"
    UPLINK_LOOP_REV = "uplink_conc"


_BASE_HOP_LABELS = {
    HopId.VEGA_WS: "WebSocket Vega Server",
    HopId.GATEWAY: "БС-2.2 (шлюз в сети)",
    HopId.NSU_SH2: "SH-2 со стороны НСУ (онлайн)",
    HopId.CONC_SH2: "SH-2 со стороны концентратора (онлайн)",
    HopId.DOWNLINK: "Downlink на SH-2 концентратора (прямой тест)",
    HopId.UPLINK_LOOP: "Uplink с SH-2 НСУ (эхо по RS-232 НСУ)",
    HopId.DB_STORE: "Запись в журнал",
    HopId.FORWARD: "Пересылка на SH-2 концентратора",
    HopId.CONC_IN: "Приём uplink с SH-2 концентратора (обратный)",
    HopId.FORWARD_NSU: "Пересылка на SH-2 НСУ",
    HopId.DOWNLINK_NSU: "Downlink на SH-2 НСУ (обратный тест)",
    HopId.UPLINK_LOOP_REV: "Uplink с SH-2 концентратора (эхо по RS-232 конц.)",
}

HOP_LABELS = dict(_BASE_HOP_LABELS)


def hop_label(hop: HopId, *, bench_mode: bool = False) -> str:
    if bench_mode:
        if hop == HopId.UPLINK_LOOP:
            return "Uplink эхо (стенд: НСУ или конц. с bench_endpoint)"
        if hop == HopId.UPLINK_LOOP_REV:
            return "Uplink эхо (стенд: конц. или НСУ с bench_endpoint)"
    return _BASE_HOP_LABELS[hop]

CHAIN_ORDER_FORWARD = [
    HopId.VEGA_WS,
    HopId.GATEWAY,
    HopId.NSU_SH2,
    HopId.CONC_SH2,
    HopId.DOWNLINK,
    HopId.UPLINK_LOOP,
    HopId.DB_STORE,
    HopId.FORWARD,
]

CHAIN_ORDER_REVERSE = [
    HopId.VEGA_WS,
    HopId.GATEWAY,
    HopId.NSU_SH2,
    HopId.CONC_SH2,
    HopId.DOWNLINK_NSU,
    HopId.UPLINK_LOOP_REV,
    HopId.CONC_IN,
    HopId.FORWARD_NSU,
]

# Совместимость со старым кодом
CHAIN_ORDER = CHAIN_ORDER_FORWARD


@dataclass
class HopResult:
    hop: HopId
    ok: bool
    detail: str = ""
    at_ms: int = 0

    def to_dict(self, *, bench_mode: bool = False) -> dict:
        return {
            "hop": self.hop.value,
            "label": hop_label(self.hop, bench_mode=bench_mode),
            "ok": self.ok,
            "detail": self.detail,
            "at_ms": self.at_ms,
        }


@dataclass
class LineTestRun:
    channel_id: int
    token: str
    mode: LineTestMode
    started_ms: int
    finished_ms: Optional[int] = None
    hops: Dict[HopId, HopResult] = field(default_factory=dict)
    _pending_leg: Optional[str] = None  # forward | reverse при mode=both
    bench_mode: bool = False

    @property
    def ok(self) -> bool:
        if self.mode == LineTestMode.FORWARD:
            required = {HopId.VEGA_WS, HopId.GATEWAY, HopId.NSU_SH2, HopId.CONC_SH2, HopId.DOWNLINK}
            return all(self.hops.get(h) and self.hops[h].ok for h in required)
        if self.mode == LineTestMode.REVERSE:
            required = {HopId.VEGA_WS, HopId.GATEWAY, HopId.NSU_SH2, HopId.CONC_SH2, HopId.DOWNLINK_NSU}
            return all(self.hops.get(h) and self.hops[h].ok for h in required)
        fwd = {HopId.VEGA_WS, HopId.GATEWAY, HopId.NSU_SH2, HopId.CONC_SH2, HopId.DOWNLINK}
        rev = {HopId.DOWNLINK_NSU}
        fwd_ok = all(self.hops.get(h) and self.hops[h].ok for h in fwd)
        rev_ok = all(self.hops.get(h) and self.hops[h].ok for h in rev)
        return fwd_ok and rev_ok

    def chain_order(self) -> List[HopId]:
        if self.mode == LineTestMode.REVERSE:
            return CHAIN_ORDER_REVERSE
        if self.mode == LineTestMode.BOTH:
            return CHAIN_ORDER_FORWARD + [
                h for h in CHAIN_ORDER_REVERSE if h not in (HopId.VEGA_WS, HopId.GATEWAY, HopId.NSU_SH2, HopId.CONC_SH2)
            ]
        return CHAIN_ORDER_FORWARD

    def set_hop(self, hop: HopId, ok: bool, detail: str = "") -> None:
        self.hops[hop] = HopResult(hop, ok, detail, int(time.time() * 1000))

    def summary(self) -> dict:
        order = self.chain_order()
        bm = self.bench_mode
        return {
            "channel_id": self.channel_id,
            "token": self.token,
            "mode": self.mode.value,
            "bench_mode": bm,
            "started_ms": self.started_ms,
            "finished_ms": self.finished_ms,
            "ok": self.ok,
            "hops": [
                self.hops[h].to_dict(bench_mode=bm)
                if h in self.hops
                else {
                    "hop": h.value,
                    "label": hop_label(h, bench_mode=bm),
                    "ok": False,
                    "detail": "не выполнено",
                    "at_ms": 0,
                }
                for h in order
            ],
        }


def new_run(
    channel_id: int,
    mode: LineTestMode = LineTestMode.FORWARD,
    *,
    bench_mode: bool = False,
) -> LineTestRun:
    return LineTestRun(
        channel_id,
        new_test_token(),
        mode,
        int(time.time() * 1000),
        bench_mode=bench_mode,
    )


def parse_line_test_mode(raw: Optional[str]) -> LineTestMode:
    if not raw:
        return LineTestMode.FORWARD
    try:
        return LineTestMode(str(raw).lower())
    except ValueError:
        return LineTestMode.FORWARD