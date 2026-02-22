from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DraftDevice:
    host: str
    device_id: str
    local_key: str
    port: int = 6668
    protocol_version: str = "auto"
    name: str | None = None
