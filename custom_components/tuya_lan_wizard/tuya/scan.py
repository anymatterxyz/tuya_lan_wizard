from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class TuyaScanDevice:
    host: str
    device_id: str | None
    version: str | None
    product_key: str | None
    raw: dict[str, Any]


def scan_lan_devices(maxretry: int = 2) -> list[TuyaScanDevice]:
    """Run tinytuya LAN scan. Sync. No HA imports here."""
    try:
        import tinytuya  # type: ignore
    except Exception as e:
        raise RuntimeError("tinytuya not available") from e

    devices = tinytuya.deviceScan(verbose=False, maxretry=maxretry)

    result: list[TuyaScanDevice] = []

    for host, info in devices.items():
        device_id = (
            info.get("gwId")
            or info.get("id")
            or info.get("device_id")
        )
        version = info.get("version")
        product_key = info.get("productKey") or info.get("product_key")

        result.append(
            TuyaScanDevice(
                host=host,
                device_id=device_id,
                version=str(version) if version is not None else None,
                product_key=product_key,
                raw=info,
            )
        )

    return result