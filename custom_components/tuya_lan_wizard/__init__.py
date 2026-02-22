from __future__ import annotations

import asyncio
import logging

import tinytuya

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import TuyaLanWizardCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[str] = ["switch", "select"]


def _mk_device(data: dict) -> tinytuya.Device:
    dev_id = (data.get("device_id") or "").strip()
    host = (data.get("host") or "").strip()
    local_key = (data.get("local_key") or "").strip()
    port = int(data.get("port", 6668))
    ver = data.get("protocol_version")

    d = tinytuya.Device(dev_id, host, local_key)
    d.port = port

    if ver and ver != "auto" and hasattr(d, "set_version"):
        d.set_version(float(ver))

    if hasattr(d, "set_socketTimeout"):
        d.set_socketTimeout(4)
    elif hasattr(d, "socketTimeout"):
        d.socketTimeout = 4

    if hasattr(d, "set_socketPersistent"):
        d.set_socketPersistent(True)

    return d


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hass.data.setdefault(DOMAIN, {})

    data = dict(entry.data)
    options = dict(entry.options)

    lock = asyncio.Lock()
    device = _mk_device(data)

    coordinator = TuyaLanWizardCoordinator(
        hass,
        device=device,
        lock=lock,
        name=f"{DOMAIN}-{entry.entry_id}",
    )

    hass.data[DOMAIN][entry.entry_id] = {
        "data": data,
        "options": options,
        "lock": lock,
        "device": device,
        "coordinator": coordinator,
    }

    # First refresh now so entities come up available quickly
    await coordinator.async_config_entry_first_refresh()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unload_ok:
        return False

    store = hass.data[DOMAIN].pop(entry.entry_id, None)
    if store:
        dev = store.get("device")
        try:
            if dev and hasattr(dev, "close"):
                dev.close()
        except Exception:
            pass

    return True