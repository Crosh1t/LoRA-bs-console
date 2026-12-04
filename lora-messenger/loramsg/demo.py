"""Всё в одном процессе: симулятор сети + хост + 4 абонента с веб-интерфейсами.

    python -m loramsg.demo                     # хост http://127.0.0.1:8080, абоненты :8081…:8084
    python -m loramsg.demo --loss 0.2 --dr 0 --time-scale 0.2

time_scale < 1 ускоряет «эфир» и дьюти-цикл (1.0 — реальные задержки SF12)."""
from __future__ import annotations

import argparse
import asyncio
import logging

from .checks import ConfigError
from .client import ClientApp
from .host import HostApp
from .sim import SimNetwork

EUIS = ["3933363845366601", "3933363845366602", "3933363845366603", "3933363845366604"]


def build_configs(loss: float = 0.0, dr: int = 0, rx2_dr: int = 0, time_scale: float = 0.2,
                  ws_port: int = 8002, rs485_base: int = 7001, web_base: int = 8080, mode: str = "poll",
                  seed=None, web_host: str = "127.0.0.1"):
    names = {str(i + 1): f"ПК-{i + 1}" for i in range(4)}
    sim = {"ws": {"host": "127.0.0.1", "port": ws_port, "path": "/"}, "login": "root", "password": "123",
           "time_scale": time_scale, "loss_up": loss, "loss_down": loss, "up_dr": dr, "rx2_dr": rx2_dr,
           "unsolicited": mode == "push", "seed": seed,
           "devices": [{"dev_eui": e, "rs485_port": rs485_base + i} for i, e in enumerate(EUIS)]}
    host = {"title": "Хост (диспетчер)", "web": {"host": web_host, "port": web_base}, "mode": mode,
            "time_scale": time_scale, "rx2_dr": rx2_dr, "default_up_dr": dr,
            "poll_interval": 60.0 * max(time_scale, 0.05),
            "server": {"type": "vega", "url": f"ws://127.0.0.1:{ws_port}/", "login": "root", "password": "123"},
            "clients": [{"id": i + 1, "dev_eui": e, "name": names[str(i + 1)]} for i, e in enumerate(EUIS)]}
    clients = [{"id": i + 1, "title": names[str(i + 1)], "web": {"host": web_host, "port": web_base + 1 + i},
                "serial": {"url": f"socket://127.0.0.1:{rs485_base + i}"}, "mode": mode,
                "time_scale": time_scale, "push_dr": dr, "peer_names": names}
               for i in range(4)]
    return sim, host, clients


async def run_demo(args) -> None:
    sim_cfg, host_cfg, client_cfgs = build_configs(args.loss, args.dr, args.rx2_dr, args.time_scale,
                                                   mode=args.mode, web_host=args.web_host)
    net = SimNetwork(sim_cfg)
    await net.start()
    host = HostApp(host_cfg)
    clients = [ClientApp(c) for c in client_cfgs]
    await asyncio.gather(host.run(), *(c.run() for c in clients))


def main() -> None:
    ap = argparse.ArgumentParser(description="Демонстрация LoRa-мессенджера в режиме симуляции")
    ap.add_argument("--loss", type=float, default=0.1, help="доля потерянных пакетов в эфире (0..1)")
    ap.add_argument("--dr", type=int, default=0, help="DR uplink абонентов (0=SF12 … 5=SF7)")
    ap.add_argument("--rx2-dr", type=int, default=0, help="DR downlink (RX2, класс C)")
    ap.add_argument("--time-scale", type=float, default=0.2, help="множитель задержек эфира")
    ap.add_argument("--mode", choices=["poll", "push"], default="poll")
    ap.add_argument("--web-host", default="127.0.0.1")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        asyncio.run(run_demo(args))
    except KeyboardInterrupt:
        print("\nОстановлено (Ctrl+C).")
    except (ConfigError, OSError) as exc:
        raise SystemExit(f"[X] {exc}\n    Демо уже запущено в другом окне, или на этом ПК работает "
                         f"IOT Vega Server (симулятор тоже занимает порт 8002) — остановите его на время демо.")


if __name__ == "__main__":
    main()
