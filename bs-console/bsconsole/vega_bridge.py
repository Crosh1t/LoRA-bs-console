"""Подключение к IOT Vega Server — встроенный vendor/loramsg или соседний lora-messenger."""
from __future__ import annotations

import sys
from pathlib import Path

_BS_ROOT = Path(__file__).resolve().parents[1]
_CANDIDATES = (
    _BS_ROOT / "vendor",
    Path(__file__).resolve().parents[2] / "lora-messenger",
)
for root in _CANDIDATES:
    if root.is_dir():
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        break

from loramsg.protocol import Sh2Reassembler, sh2_wrap_downlink  # noqa: E402
from loramsg.transports import UplinkMeta, VegaServerTransport, make_server_transport  # noqa: E402

__all__ = [
    "Sh2Reassembler",
    "sh2_wrap_downlink",
    "UplinkMeta",
    "VegaServerTransport",
    "make_server_transport",
]