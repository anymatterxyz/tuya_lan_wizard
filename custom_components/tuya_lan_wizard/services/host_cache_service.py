from __future__ import annotations

import ipaddress
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from ..const import DOMAIN

_STORE_VERSION = 1
_STORE_KEY = f"{DOMAIN}_host_cache"


def _is_valid_private_ipv4(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.version == 4 and ip.is_private


def _normalize_map(raw: dict[str, Any] | None) -> dict[str, str]:
    if not raw:
        return {}
    hosts = raw.get("hosts")
    if not isinstance(hosts, dict):
        return {}

    clean: dict[str, str] = {}
    for device_id, host in hosts.items():
        if not isinstance(device_id, str) or not isinstance(host, str):
            continue
        d = device_id.strip()
        h = host.strip()
        if not d or not _is_valid_private_ipv4(h):
            continue
        clean[d] = h
    return clean


async def load_host_cache(hass: HomeAssistant) -> dict[str, str]:
    store: Store[dict[str, Any]] = Store(hass, _STORE_VERSION, _STORE_KEY)
    payload = await store.async_load()
    return _normalize_map(payload)


async def save_host_cache(hass: HomeAssistant, hosts: dict[str, str]) -> None:
    store: Store[dict[str, Any]] = Store(hass, _STORE_VERSION, _STORE_KEY)
    await store.async_save({"hosts": hosts})
