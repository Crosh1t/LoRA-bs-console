"""Сквозная проверка в режиме симуляции: симулятор Vega Server + 4 SH-2, хост, 4 абонента.

Все узлы общаются через настоящие сокеты (WebSocket JSON API и TCP «RS-485»), в эфире
теряется часть пакетов, соблюдается дьюти-цикл (с ускорением времени)."""
import asyncio
import json
import time
import unittest

import aiohttp

from loramsg.client import ClientApp
from loramsg.demo import build_configs
from loramsg.host import HostApp
from loramsg.protocol import BROADCAST, HOST_ID
from loramsg.sim import SimNetwork

CYR = ("Внимание всем постам: проверка связи через LoRaWAN. Подтвердите приём этого длинного "
       "сообщения, оно будет разбито на несколько фрагментов и собрано обратно.")


class Cluster:
    def __init__(self, base: int, loss: float, dr: int, mode: str = "poll", time_scale: float = 0.02):
        sim, host, clients = build_configs(loss=loss, dr=dr, rx2_dr=dr, time_scale=time_scale,
                                           ws_port=base, rs485_base=base + 10, web_base=base + 20,
                                           mode=mode, seed=42)
        self.web_base = base + 20
        self.net = SimNetwork(sim)
        self.host = HostApp(host)
        self.clients = {c["id"]: ClientApp(c) for c in clients}
        self.tasks = []

    async def __aenter__(self):
        self.runner = await self.net.start()
        self.tasks = [asyncio.create_task(self.host.run())]
        self.tasks += [asyncio.create_task(c.run()) for c in self.clients.values()]
        return self

    async def __aexit__(self, *exc):
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.runner.cleanup()


def inbox(app, src=None, text=None):
    return [m for m in app.messages.values()
            if m.get("dir") in ("in",) and (src is None or m["src"] == src) and (text is None or m["text"] == text)]


async def wait_for(cond, timeout, what):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if cond():
            return time.monotonic() - t0
        await asyncio.sleep(0.1)
    raise AssertionError(f"не дождались: {what}")


class E2ETests(unittest.IsolatedAsyncioTestCase):
    async def test_poll_mode_with_losses(self):
        async with Cluster(19000, loss=0.15, dr=0) as cl:
            h, c = cl.host, cl.clients
            await wait_for(lambda: all(s.online for s in h.clients.values()), 60, "все абоненты в сети")

            # 1. абонент → хост
            r1 = c[1].send_text(HOST_ID, "Привет, хост! Это ПК-1.")
            # 2. хост → абонент, длинное кириллическое сообщение через HTTP API веб-интерфейса
            async with aiohttp.ClientSession() as s:
                async with s.post(f"http://127.0.0.1:{cl.web_base}/api/send", json={"dst": 3, "text": CYR}) as resp:
                    body = await resp.json()
                    self.assertTrue(body["ok"])
                    self.assertGreater(body["message"]["fragments"], 1)
                async with s.get(f"http://127.0.0.1:{cl.web_base}/api/state") as resp:
                    st = await resp.json()
                    self.assertEqual(st["role"], "host")
                    self.assertEqual(len(st["peers"]), 5)
            # 3. абонент → абонент через хост, с квитанцией конечной доставки
            r3 = c[2].send_text(4, "ПК-2 вызывает ПК-4")
            # 4. рассылка от хоста
            h.send_text(BROADCAST, "Общий сбор в 15:00")
            # 5. рассылка от абонента
            c[1].send_text(BROADCAST, "ПК-1 всем: тест")

            await wait_for(lambda: inbox(h, 1, "Привет, хост! Это ПК-1."), 120, "ПК-1 → хост")
            await wait_for(lambda: c[1].messages[r1["uid"]]["status"] == "delivered", 120, "статус ПК-1")
            await wait_for(lambda: inbox(c[3], HOST_ID, CYR), 180, "хост → ПК-3 (длинное)")
            await wait_for(lambda: inbox(c[4], 2, "ПК-2 вызывает ПК-4"), 180, "ПК-2 → ПК-4")
            await wait_for(lambda: c[2].messages[r3["uid"]]["status"] == "delivered", 180, "квитанция ПК-2")
            for i in (1, 2, 3, 4):
                await wait_for(lambda i=i: inbox(c[i], HOST_ID, "Общий сбор в 15:00"), 180, f"рассылка → ПК-{i}")
            await wait_for(lambda: inbox(h, 1, "ПК-1 всем: тест"), 180, "рассылка ПК-1 → хост")
            for i in (2, 3, 4):
                await wait_for(lambda i=i: inbox(c[i], 1, "ПК-1 всем: тест"), 180, f"рассылка ПК-1 → ПК-{i}")

            # ни одного дубликата
            self.assertEqual(len(inbox(c[3], HOST_ID, CYR)), 1)
            self.assertEqual(len(inbox(c[4], 2, "ПК-2 вызывает ПК-4")), 1)
            stats = cl.net.stats()
            lost = sum(s["up_lost"] + s["down_lost"] for s in stats.values())
            self.assertGreater(lost, 0, "в тесте должны быть потери, иначе повторы не проверены")
            print("\nстатистика симулятора:", json.dumps(stats, ensure_ascii=False))

    async def test_push_mode(self):
        async with Cluster(19100, loss=0.1, dr=5, mode="push") as cl:
            h, c = cl.host, cl.clients
            await asyncio.sleep(0.5)
            c[3].send_text(HOST_ID, "push: ПК-3 → хост")
            r = c[1].send_text(2, "push: ПК-1 → ПК-2")
            h.send_text(4, "push: хост → ПК-4")
            await wait_for(lambda: inbox(h, 3, "push: ПК-3 → хост"), 90, "push ПК-3 → хост")
            await wait_for(lambda: inbox(c[2], 1, "push: ПК-1 → ПК-2"), 90, "push ПК-1 → ПК-2")
            await wait_for(lambda: c[1].messages[r["uid"]]["status"] == "delivered", 90, "push квитанция")
            await wait_for(lambda: inbox(c[4], HOST_ID, "push: хост → ПК-4"), 90, "push хост → ПК-4")


if __name__ == "__main__":
    unittest.main()
