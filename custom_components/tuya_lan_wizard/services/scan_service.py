from __future__ import annotations

from dataclasses import dataclass

from homeassistant.core import HomeAssistant

from ..tuya.scan import TuyaScanDevice, scan_lan_devices


@dataclass(frozen=True, slots=True)
class ScanResult:
    devices: list[TuyaScanDevice]


async def scan_devices(hass: HomeAssistant) -> ScanResult:
    """Scan LAN for Tuya devices (runs in executor)."""
    devices = await hass.async_add_executor_job(scan_lan_devices)
    # Stable ordering for UI: by host
    devices = sorted(devices, key=lambda d: d.host)
    return ScanResult(devices=devices)