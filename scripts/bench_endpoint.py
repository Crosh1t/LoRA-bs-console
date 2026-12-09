#!/usr/bin/env python3
"""Утилита эндпоинта стенда: RS-232/RS485 (Pulsar) ↔ SH-2.

Режимы:
  echo            — отражать всё принятое обратно в порт (проверка линии RS-232)
  chat            — stdin → порт, порт → stdout (ручной обмен НСУ↔конц. через LoRa реле)
  line_test_helper — при кадре BS Console (magic bc01) ответить тем же payload (uplink SH-2)
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time

MAGIC = b"\xbc\x01"

try:
    import serial
except ImportError:
    print("Требуется pyserial: pip install pyserial", file=sys.stderr)
    sys.exit(1)


def is_bs_service(buf: bytes) -> bool:
    return len(buf) >= 2 and buf[:2] == MAGIC


def stdin_to_port(ser: serial.Serial) -> None:
    for line in sys.stdin:
        data = line.encode("utf-8", errors="replace")
        if not data.endswith(b"\n"):
            data += b"\n"
        ser.write(data)
        ser.flush()


def run_echo(ser: serial.Serial) -> None:
    print(f"echo: {ser.port} @ {ser.baudrate} — Ctrl+C для выхода", flush=True)
    while True:
        chunk = ser.read(4096)
        if chunk:
            ser.write(chunk)
            ser.flush()
            sys.stdout.buffer.write(chunk)
            sys.stdout.flush()


def run_chat(ser: serial.Serial) -> None:
    print(f"chat: {ser.port} @ {ser.baudrate} — ввод с клавиатуры → LoRa, ответы в консоль", flush=True)
    t = threading.Thread(target=stdin_to_port, args=(ser,), daemon=True)
    t.start()
    while True:
        chunk = ser.read(4096)
        if chunk:
            sys.stdout.buffer.write(chunk)
            sys.stdout.flush()


def run_line_test_helper(ser: serial.Serial) -> None:
    print(
        f"line_test_helper: {ser.port} @ {ser.baudrate} — эхо служебных кадров bc01 для теста линии",
        flush=True,
    )
    buf = bytearray()
    while True:
        chunk = ser.read(512)
        if not chunk:
            time.sleep(0.02)
            continue
        buf.extend(chunk)
        while len(buf) >= 10:
            if buf[:2] != MAGIC:
                # сброс до следующего magic
                i = buf.find(MAGIC)
                if i < 0:
                    buf.clear()
                    break
                del buf[:i]
                continue
            # минимальный служебный кадр BS Console: magic(2)+type+ch+seq(4)+payload
            frame_len = 8 + max(0, len(buf) - 8)
            if len(buf) < 8:
                break
            # полный кадр line_test: token 16 + double 8 = 24 → 8+24=32
            want = 32 if len(buf) >= 32 else len(buf)
            frame = bytes(buf[:want])
            if len(frame) < 10:
                break
            if is_bs_service(frame):
                ser.write(frame)
                ser.flush()
                print(f"→ эхо служебного кадра {len(frame)} Б", flush=True)
            del buf[: len(frame)]
        if len(buf) > 4096:
            del buf[:-256]


def main() -> None:
    ap = argparse.ArgumentParser(description="Эндпоинт стенда BS Console (RS-232 через Pulsar)")
    ap.add_argument(
        "mode",
        choices=("echo", "chat", "line_test_helper"),
        help="echo | chat | line_test_helper",
    )
    ap.add_argument("--port", default=os.environ.get("BENCH_SERIAL_PORT", "COM3"))
    ap.add_argument("--baud", type=int, default=int(os.environ.get("BENCH_SERIAL_BAUD", "9600")))
    ap.add_argument("--timeout", type=float, default=0.1)
    args = ap.parse_args()

    ser = serial.Serial(
        port=args.port,
        baudrate=args.baud,
        timeout=args.timeout,
        write_timeout=2,
    )
    try:
        if args.mode == "echo":
            run_echo(ser)
        elif args.mode == "chat":
            run_chat(ser)
        else:
            run_line_test_helper(ser)
    except KeyboardInterrupt:
        print("\nВыход.", flush=True)
    finally:
        ser.close()


if __name__ == "__main__":
    main()