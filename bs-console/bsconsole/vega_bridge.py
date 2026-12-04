"""Подключение к IOT Vega Server — переиспользует loramsg из соседнего lora-messenger."""
from __future__ import annotations

import sys
from pathlib import Path

_LORAMSG_ROOT = Path(__file__).resolve().parents[2] / "lora-messenger"
if _LORAMSG_ROOT.is_dir() and str(_LORAMSG_ROOT) not in sys.path:
    sys.path.insert(0, str(_LORAMSG_ROOT))

from loramsg.protocol import Sh2Reassembler, sh2_wrap_downlink  # noqa: E402
from loramsg.transports import UplinkMeta, VegaServerTransport, make_server_transport  # noqa: E402

__all__ = [
    "Sh2Reassembler",
    "sh2_wrap_downlink",
    "UplinkMeta",
    "VegaServerTransport",
    "make_server_transport",
]