"""Планировщик автоотправки служебных кадров (интервал ≥ 1 с)."""
from __future__ import annotations

import asyncio
from typing import Awaitable, Callable, Dict, Optional

SendFn = Callable[[int], Awaitable[bool]]


class AutoSendScheduler:
    def __init__(self, send_fn: SendFn, min_interval: float = 1.0) -> None:
        self._send = send_fn
        self.min_interval = max(1.0, min_interval)
        self._tasks: Dict[int, asyncio.Task] = {}
        self._intervals: Dict[int, float] = {}
        self._seq: Dict[int, int] = {}

    def set_channel(self, channel_id: int, interval_sec: Optional[float]) -> None:
        self.stop_channel(channel_id)
        if not interval_sec or interval_sec < self.min_interval:
            return
        self._intervals[channel_id] = float(interval_sec)
        self._seq.setdefault(channel_id, 0)
        self._tasks[channel_id] = asyncio.create_task(self._loop(channel_id))

    def stop_channel(self, channel_id: int) -> None:
        t = self._tasks.pop(channel_id, None)
        if t:
            t.cancel()
        self._intervals.pop(channel_id, None)

    def stop_all(self) -> None:
        for cid in list(self._tasks):
            self.stop_channel(cid)

    async def _loop(self, channel_id: int) -> None:
        while channel_id in self._intervals:
            interval = self._intervals[channel_id]
            try:
                await self._send(channel_id)
            except Exception:
                pass
            await asyncio.sleep(interval)