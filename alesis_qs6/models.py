from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Identity:
    model: str
    revision: str
    device_id: int
    raw_frame: bytes


@dataclass(frozen=True)
class DumpResult:
    category: str
    selector: int | None
    revision: str
    frame_length: int
    read_time: datetime
    raw_frame: bytes
