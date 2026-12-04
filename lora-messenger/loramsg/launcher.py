"""Единая точка входа: стартовая страница выбора роли и настроек, затем чат в той же вкладке.

    python -m loramsg                      открыть стартовую страницу http://127.0.0.1:8080
    python -m loramsg --auto               сразу запустить последнюю сохранённую роль
    python -m loramsg --port 8090          другой порт веб-интерфейса

Роль «Создать сервер» — хост (IOT Vega Server на этом ПК), «Подключиться к серверу» — абонент (SH-2 на COM-порту).
Настройки сохраняются в configs/my-host.json и configs/my-client.json (тот же формат, что у run-host/run-client),
выбранная роль — в configs/launcher.json.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import copy
import io
import json
import logging
import os
import re
import webbrowser
from pathlib import Path
from typing import Optional, Tuple

from aiohttp import web

from .checks import (ConfigError, check_client_config, check_host_config, explain_bind_error,
                     list_serial_ports, normalize_eui)
from .protocol import CLIENT_IDS

log = logging.getLogger("loramsg.launcher")
STATIC = Path(__file__).parent / "static"
CONFIG_DIR = Path(__file__).resolve().parent.parent / "configs"
DEFAULT_PORT = 8080
BAUDRATES = (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)

HOST_TEMPLATE = {
    "title": "Сервер (хост)",
    "web": {"host": "127.0.0.1", "port": DEFAULT_PORT},
    "mode": "poll",
    "server": {"type": "vega", "url": "ws://127.0.0.1:8002/", "login": "messenger", "password": "", "fport": 2},
    "clients": [],
    "history_file": "history_host.jsonl",
}
CLIENT_TEMPLATE = {
    "id": 1,
    "title": "ПК-1",
    "web": {"host": "127.0.0.1", "port": DEFAULT_PORT},
    "serial": {"url": "COM3", "baudrate": 9600},
    "mode": "poll",
    "answer_idle": True,
    "peer_names": {"0": "Хост", "1": "ПК-1", "2": "ПК-2", "3": "ПК-3", "4": "ПК-4"},
    "history_file": "history_client.jsonl",
}


class Settings:
    """Файлы настроек стартовой страницы."""

    def __init__(self, config_dir: Path = CONFIG_DIR) -> None:
        self.dir = Path(config_dir)
        self.host_path = self.dir / "my-host.json"
        self.client_path = self.dir / "my-client.json"
        self.state_path = self.dir / "launcher.json"

    @staticmethod
    def _read(path: Path) -> Optional[dict]:
        if not path.exists():
            return None
        try:
            with path.open(encoding="utf-8-sig") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else None
        except (ValueError, OSError):
            log.warning("не удалось прочитать %s — будут показаны настройки по умолчанию", path)
            return None

    def _write(self, path: Path, data: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def host(self) -> dict:
        return _merge(HOST_TEMPLATE, self._read(self.host_path) or {})

    def client(self) -> dict:
        return _merge(CLIENT_TEMPLATE, self._read(self.client_path) or {})

    def state(self) -> dict:
        return {"role": None, "autostart": False, **(self._read(self.state_path) or {})}

    def save(self, role: str, cfg: dict, autostart: Optional[bool] = None) -> None:
        self._write(self.host_path if role == "host" else self.client_path, cfg)
        st = self.state()
        st["role"] = role
        if autostart is not None:
            st["autostart"] = bool(autostart)
        self._write(self.state_path, st)

    def path_of(self, role: str) -> Path:
        return self.host_path if role == "host" else self.client_path


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _port(value, default: int = DEFAULT_PORT) -> int:
    try:
        p = int(value)
    except (TypeError, ValueError):
        return default
    return p if 1 <= p <= 65535 else default


def build_host_config(form: dict, base: Optional[dict] = None) -> dict:
    """Конфиг хоста из полей формы; прочие (расширенные) ключи берутся из base."""
    cfg = _merge(HOST_TEMPLATE, base or {})
    cfg["title"] = str(form.get("title") or cfg["title"]).strip()
    srv = cfg.setdefault("server", {})
    srv["type"] = "vega"
    srv["url"] = str(form.get("url", srv.get("url", ""))).strip()
    srv["login"] = str(form.get("login", srv.get("login", ""))).strip()
    srv["password"] = str(form.get("password", srv.get("password", "")))
    clients = []
    for row in form.get("clients", []):
        eui = normalize_eui(row.get("dev_eui", ""))
        if not row.get("enabled", True) or not eui:
            continue
        cid = int(row.get("id"))
        clients.append({"id": cid, "dev_eui": eui, "name": str(row.get("name") or f"ПК-{cid}").strip()})
    cfg["clients"] = clients
    cfg.setdefault("web", {})["port"] = _port(form.get("web_port", cfg["web"].get("port")))
    return cfg


def build_client_config(form: dict, base: Optional[dict] = None) -> dict:
    cfg = _merge(CLIENT_TEMPLATE, base or {})
    try:
        cfg["id"] = int(form.get("id", cfg["id"]))
    except (TypeError, ValueError):
        cfg["id"] = None
    if form.get("link") == "snr":
        ip = str(form.get("snr_ip", "")).strip()
        port = str(form.get("snr_port", "")).strip()
        url = f"socket://{ip}:{port}" if ip and port else ""
    else:
        url = str(form.get("com", "")).strip()
    ser = cfg.setdefault("serial", {})
    ser["url"] = url
    try:
        ser["baudrate"] = int(form.get("baudrate", ser.get("baudrate", 9600)))
    except (TypeError, ValueError):
        ser["baudrate"] = form.get("baudrate")
    names = dict(cfg.get("peer_names") or {})
    for k, v in (form.get("names") or {}).items():
        if str(v).strip():
            names[str(k)] = str(v).strip()
    cfg["peer_names"] = names
    me = names.get(str(cfg["id"])) if cfg["id"] is not None else None
    cfg["title"] = str(form.get("title") or me or f"Абонент {cfg['id']}").strip()
    cfg.setdefault("web", {})["port"] = _port(form.get("web_port", cfg["web"].get("port")))
    return cfg


def validate(role: str, cfg: dict) -> Tuple[list, list]:
    if role == "host":
        errors, warnings = check_host_config(cfg)
        errors = [_human(e, cfg) for e in errors]
    else:
        errors, warnings = check_client_config(cfg)
        if cfg.get("id") is None:
            errors = ["выберите номер этого ПК (1…4)"] + [e for e in errors if not e.startswith("id")]
    return errors, warnings


def _human(text: str, cfg: dict) -> str:
    """Тексты проверок написаны для JSON; на форме нужны названия полей."""
    repl = (("server.url", "«Адрес Vega Server»"), ("server.login", "«Логин»"),
            ("server.password", "«Пароль»"), ("список \"clients\" пуст — добавьте хотя бы одного абонента",
                                               "включите хотя бы одного абонента и впишите его DevEUI"),
            (" в host.json", ""))
    for a, b in repl:
        text = text.replace(a, b)

    def _row(m: "re.Match") -> str:
        clients = cfg.get("clients", [])
        i = int(m.group(1))
        name = clients[i].get("name") if i < len(clients) else f"№{i + 1}"
        return f"абонент «{name}», {'DevEUI' if m.group(2) == 'dev_eui' else 'номер'}"

    return re.sub(r"clients\[(\d+)\]\.(dev_eui|id)", _row, text)


def form_from_config(role: str, cfg: dict) -> dict:
    """Значения полей формы из сохранённого конфига (обратное к build_*_config)."""
    if role == "host":
        srv = cfg.get("server", {})
        by_id = {}
        for c in cfg.get("clients", []):
            try:
                by_id[int(c.get("id"))] = c
            except (TypeError, ValueError):
                continue
        rows = []
        for cid in CLIENT_IDS:
            c = by_id.get(cid)
            rows.append({"id": cid, "enabled": c is not None or (not by_id and cid == 1),
                         "name": (c or {}).get("name", f"ПК-{cid}"), "dev_eui": (c or {}).get("dev_eui", "")})
        return {"title": cfg.get("title", ""), "url": srv.get("url", ""), "login": srv.get("login", ""),
                "password": srv.get("password", ""), "clients": rows,
                "web_port": cfg.get("web", {}).get("port", DEFAULT_PORT),
                "server_type": srv.get("type", "vega")}
    url = str(cfg.get("serial", {}).get("url", ""))
    snr_ip, snr_port = "", "8000"
    if url.startswith("socket://"):
        hostport = url[len("socket://"):]
        snr_ip, _, snr_port = hostport.rpartition(":")
    names = {str(k): v for k, v in (cfg.get("peer_names") or {}).items()}
    return {"id": cfg.get("id"), "title": cfg.get("title", ""),
            "link": "snr" if url.startswith("socket://") else "com",
            "com": "" if url.startswith("socket://") else url, "snr_ip": snr_ip, "snr_port": snr_port,
            "baudrate": cfg.get("serial", {}).get("baudrate", 9600), "names": names,
            "web_port": cfg.get("web", {}).get("port", DEFAULT_PORT)}


# ---------------------------------------------------------------- проверки «Проверить связь»
async def check_server(cfg_path: Path) -> Tuple[int, str]:
    from . import diag

    args = argparse.Namespace(config=str(cfg_path), url=None, login=None, password=None, client=None, dev=None,
                              send_text=None, send_hex=None, listen=0)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            rc = await asyncio.wait_for(diag._server(args), 25)
        except asyncio.TimeoutError:
            print("[X]  сервер не ответил за 25 с")
            rc = 2
    return rc, buf.getvalue()


async def check_port(url: str, baudrate: int) -> Tuple[int, str]:
    from . import diag

    def _probe() -> Tuple[int, str]:
        buf = io.StringIO()
        ser = None
        with contextlib.redirect_stdout(buf):
            ser = diag._open_serial(url, baudrate)
            if ser is not None:
                ser.close()
                print(f"[OK] порт {url} открывается ({baudrate} бод, 8N1). "
                      f"Обмен с SH-2 проверится после запуска: сервер должен начать опрос этого ПК.")
        return (0 if ser is not None else 2), buf.getvalue()

    return await asyncio.to_thread(_probe)


# ---------------------------------------------------------------- веб-страница выбора роли
class Launcher:
    def __init__(self, settings: Settings, port: int, bind: str = "127.0.0.1") -> None:
        self.settings = settings
        self.port = port
        self.bind = bind
        self.error = ""
        self.chosen: Optional[Tuple[str, dict]] = None
        self.ready = asyncio.Event()

    def _snapshot(self) -> dict:
        st = self.settings.state()
        return {"launcher": True, "role": st.get("role"), "autostart": st.get("autostart", False),
                "error": self.error,
                "host": form_from_config("host", self.settings.host()),
                "client": form_from_config("client", self.settings.client()),
                "ports": [{"device": d, "description": desc} for d, desc, _h in list_serial_ports()],
                "baudrates": list(BAUDRATES),
                "paths": {"host": str(self.settings.host_path), "client": str(self.settings.client_path)}}

    async def _index(self, _request: web.Request) -> web.Response:
        return web.FileResponse(STATIC / "start.html")

    async def _get(self, _request: web.Request) -> web.Response:
        return web.json_response(self._snapshot(), dumps=lambda o: json.dumps(o, ensure_ascii=False))

    def _from_body(self, body: dict) -> Tuple[str, dict]:
        role = body.get("role")
        if role not in ("host", "client"):
            raise ValueError("выберите роль: «Создать сервер» или «Подключиться к серверу»")
        form = body.get(role) or {}
        if role == "host":
            return role, build_host_config(form, self.settings.host())
        return role, build_client_config(form, self.settings.client())

    async def _save(self, request: web.Request) -> web.Response:
        body = await request.json()
        action = body.get("action", "save")
        try:
            role, cfg = self._from_body(body)
        except (ValueError, TypeError) as exc:
            return web.json_response({"ok": False, "errors": [str(exc)], "warnings": []}, status=400)
        errors, warnings = validate(role, cfg)
        if action == "check":
            if role == "host":
                url_err = [e for e in errors if "Адрес" in e or "Логин" in e or "Пароль" in e]
                if url_err:
                    return web.json_response({"ok": False, "errors": url_err, "warnings": warnings})
                self.settings.save(role, cfg)
                rc, out = await check_server(self.settings.path_of(role))
            else:
                port_err = [e for e in errors if "serial" in e]
                if port_err:
                    return web.json_response({"ok": False, "errors": port_err, "warnings": warnings})
                self.settings.save(role, cfg)
                rc, out = await check_port(cfg["serial"]["url"], int(cfg["serial"].get("baudrate", 9600)))
            return web.json_response({"ok": rc == 0, "errors": [], "warnings": warnings, "output": out},
                                     dumps=lambda o: json.dumps(o, ensure_ascii=False))
        if errors:
            return web.json_response({"ok": False, "errors": errors, "warnings": warnings},
                                     dumps=lambda o: json.dumps(o, ensure_ascii=False))
        self.settings.save(role, cfg, body.get("autostart"))
        if action == "start":
            self.error = ""
            self.chosen = (role, cfg)
            asyncio.get_running_loop().call_later(0.3, self.ready.set)
        return web.json_response({"ok": True, "errors": [], "warnings": warnings,
                                  "saved": str(self.settings.path_of(role)),
                                  "web_port": cfg["web"]["port"]},
                                 dumps=lambda o: json.dumps(o, ensure_ascii=False))

    async def choose(self) -> Tuple[str, dict]:
        """Показать страницу и дождаться «Запустить»."""
        self.ready.clear()
        self.chosen = None
        app = web.Application()
        app.router.add_get("/", self._index)
        app.router.add_get("/api/setup", self._get)
        app.router.add_post("/api/setup", self._save)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            await web.TCPSite(runner, self.bind, self.port).start()
        except OSError as exc:
            await runner.cleanup()
            raise ConfigError(explain_bind_error(exc, self.bind, self.port)) from None
        print(f"Стартовая страница: http://127.0.0.1:{self.port}/  (Ctrl+C — выход)")
        try:
            await self.ready.wait()
        finally:
            await runner.cleanup()
        assert self.chosen is not None
        return self.chosen


def make_app(role: str, cfg: dict):
    if role == "host":
        from .host import HostApp

        return HostApp(cfg)
    from .client import ClientApp

    return ClientApp(cfg)


async def run_loop(settings: Settings, port: int, auto: bool = False, open_browser: bool = True,
                   max_cycles: Optional[int] = None) -> None:
    """Стартовая страница → чат → (кнопка «Настройки») → стартовая страница → …"""
    st = settings.state()
    launcher = Launcher(settings, port)
    pending: Optional[Tuple[str, dict]] = None
    if (auto or st.get("autostart")) and st.get("role") in ("host", "client"):
        role = st["role"]
        cfg = settings.host() if role == "host" else settings.client()
        errors, _w = validate(role, cfg)
        if errors:
            launcher.error = "Автозапуск отменён — исправьте настройки: " + "; ".join(errors)
        else:
            pending = (role, cfg)
    if open_browser:
        url_port = pending[1]["web"]["port"] if pending else port
        asyncio.get_running_loop().call_later(1.0, webbrowser.open, f"http://127.0.0.1:{url_port}/")
    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        cycles += 1
        if pending is None:
            pending = await launcher.choose()
        role, cfg = pending
        pending = None
        cfg = copy.deepcopy(cfg)
        cfg.setdefault("web", {})["port"] = _port(cfg["web"].get("port"), port)
        errors, warnings = validate(role, cfg)
        if errors:
            launcher.error = "исправьте настройки: " + "; ".join(errors)
            continue
        for w in warnings:
            log.warning("%s", w)
        try:
            app = make_app(role, cfg)
        except (ValueError, KeyError, TypeError) as exc:
            launcher.error = f"не удалось запустить: {exc}"
            continue
        back = asyncio.Event()
        app.on_reconfigure = back.set
        launcher.port = int(cfg["web"]["port"])
        task = asyncio.create_task(app.run())
        waiter = asyncio.create_task(back.wait())
        await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        waiter.cancel()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            # SerialLink закрывает порт в своём потоке не сразу
            await asyncio.sleep(1.2)
            launcher.error = ""
            continue
        exc = task.exception()
        launcher.error = f"программа остановилась: {exc}" if exc else "программа остановилась"
        if isinstance(exc, ConfigError) and "уже занят" in str(exc):
            raise exc


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m loramsg", description="LoRa-мессенджер: выбор роли и запуск")
    ap.add_argument("--auto", action="store_true", help="сразу запустить последнюю сохранённую роль")
    ap.add_argument("--port", type=int, default=None, help=f"порт веб-интерфейса (по умолчанию {DEFAULT_PORT})")
    ap.add_argument("--config-dir", default=str(CONFIG_DIR), help="папка для my-host.json / my-client.json")
    ap.add_argument("--no-browser", action="store_true", help="не открывать браузер автоматически")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings(Path(args.config_dir))
    port = args.port
    if port is None:
        st = settings.state()
        saved = settings.host() if st.get("role") == "host" else settings.client()
        port = _port(saved.get("web", {}).get("port"))
    try:
        asyncio.run(run_loop(settings, port, auto=args.auto, open_browser=not args.no_browser))
    except KeyboardInterrupt:
        print("\nОстановлено (Ctrl+C).")
    except ConfigError as exc:
        raise SystemExit(f"[X] {exc}")


if __name__ == "__main__":
    main()
