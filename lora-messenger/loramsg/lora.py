"""Радиопараметры LoRaWAN RU864: время в эфире, лимиты payload, дьюти-цикл."""
from __future__ import annotations

import asyncio
import math
import re
import time
from typing import Optional, Tuple

LORAWAN_OVERHEAD = 13  # MHDR(1) + FHDR(7, без FOpts) + FPort(1) + MIC(4)

# RU864 (LoRaWAN Regional Parameters RP002): DR -> (SF, BW Гц, макс. прикладной payload N, байт)
RU864_DR = {
    0: (12, 125_000, 51),
    1: (11, 125_000, 51),
    2: (10, 125_000, 51),
    3: (9, 125_000, 115),
    4: (8, 125_000, 222),
    5: (7, 125_000, 222),
    6: (7, 250_000, 222),
}

# Решение ГКРЧ № 07-20-03-001 (ред. 2023): 868,7–869,2 МГц — 10 % (или LBT), 864–865 МГц — 0,1 %.
DUTY_868_7_869_2 = 0.10
DUTY_864_865 = 0.001


def airtime(app_payload: int, sf: int = 12, bw: int = 125_000, cr: int = 1, preamble: int = 8,
            lorawan: bool = True) -> float:
    """Время в эфире, с (формула Semtech AN1200.13). app_payload — байты FRMPayload."""
    pl = app_payload + (LORAWAN_OVERHEAD if lorawan else 0)
    tsym = (2 ** sf) / bw
    de = 1 if (bw == 125_000 and sf >= 11) else 0
    ih, crc = 0, 1
    n = 8 + max(math.ceil((8 * pl - 4 * sf + 28 + 16 * crc - 20 * ih) / (4 * (sf - 2 * de))) * (cr + 4), 0)
    return (preamble + 4.25) * tsym + n * tsym


def airtime_dr(app_payload: int, dr: int) -> float:
    sf, bw, _ = RU864_DR.get(dr, RU864_DR[0])
    return airtime(app_payload, sf, bw)


def max_payload(dr: int) -> int:
    return RU864_DR.get(dr, RU864_DR[0])[2]


_DR_RE = re.compile(r"SF(\d+)\s*BW(\d+)")


def parse_dr_string(s: Optional[str]) -> Optional[Tuple[int, int]]:
    """'SF12 BW125 4/5' -> (12, 125000)."""
    if not s:
        return None
    m = _DR_RE.search(s)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)) * 1000


def dr_from_sf(sf: int, bw: int = 125_000) -> int:
    for dr, (s, b, _) in RU864_DR.items():
        if s == sf and b == bw:
            return dr
    return 0


class DutyCycle:
    """Модель «время молчания»: после передачи длительностью T канал занят T*(1/d - 1).

    time_scale < 1 ускоряет все ожидания (только для симуляции)."""

    def __init__(self, fraction: float, time_scale: float = 1.0, clock=time.monotonic) -> None:
        self.fraction = fraction
        self.time_scale = time_scale
        self.clock = clock
        self.free_at = 0.0

    def wait_time(self) -> float:
        return max(0.0, self.free_at - self.clock())

    def register(self, toa: float) -> None:
        if self.fraction >= 1.0:
            return
        now = self.clock()
        start = max(now, self.free_at)
        self.free_at = start + toa * self.time_scale / self.fraction

    async def acquire(self, toa: float) -> float:
        """Ждёт, пока передача разрешена, и резервирует эфир. Возвращает время ожидания."""
        waited = self.wait_time()
        if waited > 0:
            await asyncio.sleep(waited)
        self.register(toa)
        return waited
