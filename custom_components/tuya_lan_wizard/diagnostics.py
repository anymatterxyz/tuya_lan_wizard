from __future__ import annotations

from copy import deepcopy
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .services.profile_service import detect_capabilities, resolve_profile


def _redact(data: Any) -> Any:
    if isinstance(data, dict):
        out: dict[str, Any] = {}
        for key, value in data.items():
            if str(key).lower() in {"local_key", "access_secret", "api_secret", "secret"}:
                out[key] = "***redacted***"
            else:
                out[key] = _redact(value)
        return out
    if isinstance(data, list):
        return [_redact(x) for x in data]
    return data


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    store = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    data = deepcopy(dict(entry.data))
    options = deepcopy(dict(entry.options))
    runtime = {}
    coordinator = store.get("coordinator")
    if coordinator is not None:
        runtime = {
            "last_update_success": bool(getattr(coordinator, "last_update_success", False)),
            "data": deepcopy(getattr(coordinator, "data", None)),
        }

    effective = dict(data)
    override = str(options.get("device_profile") or "auto").strip()
    if override and override != "auto":
        effective["profile"] = override

    payload = {
        "entry_id": entry.entry_id,
        "title": entry.title,
        "data": data,
        "options": options,
        "resolved_profile": resolve_profile(effective),
        "capabilities": detect_capabilities(effective),
        "runtime": runtime,
    }
    return _redact(payload)
