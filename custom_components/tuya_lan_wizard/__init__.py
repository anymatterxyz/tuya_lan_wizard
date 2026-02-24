from __future__ import annotations

import asyncio
import json
import logging

import tinytuya
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .coordinator import TuyaLanWizardCoordinator
from .panel import async_setup_panel
from .services.cloud_service import CloudServiceError, debug_cloud_device
from .services.profile_service import resolve_profile

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[str] = ["fan", "switch", "select", "sensor", "button"]
SERVICE_DEBUG_CLOUD_DEVICE = "debug_cloud_device"
_AUTH_STORE_VERSION = 1
_AUTH_STORE_KEY = f"{DOMAIN}_panel_auth"
_DEBUG_STORE_VERSION = 1
_DEBUG_STORE_KEY = f"{DOMAIN}_cloud_debug_last"

SERVICE_DEBUG_SCHEMA = vol.Schema(
    {
        vol.Required("device_id"): str,
        vol.Optional("access_id"): str,
        vol.Optional("access_secret"): str,
        vol.Optional("region"): vol.In(["eu", "us", "cn", "in"]),
    }
)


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
    hass.data.setdefault(DOMAIN, {})
    _register_services(hass)
    try:
        await async_setup_panel(hass)
    except Exception:
        _LOGGER.exception("Failed to setup Tuya LAN Wizard panel during integration setup")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hass.data.setdefault(DOMAIN, {})
    _register_services(hass)
    try:
        await async_setup_panel(hass)
    except Exception:
        # Panel is optional for runtime entities. Do not block entry setup.
        _LOGGER.exception("Failed to setup Tuya LAN Wizard panel during entry setup")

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

    _cleanup_legacy_entities(hass, entry, data, options)

    # Do not fail entry setup on first poll error. Device can come online later.
    await coordinator.async_refresh()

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


def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_DEBUG_CLOUD_DEVICE):
        return
    hass.services.async_register(
        DOMAIN,
        SERVICE_DEBUG_CLOUD_DEVICE,
        _async_handle_debug_cloud_device,
        schema=SERVICE_DEBUG_SCHEMA,
    )


async def _load_panel_auth(hass: HomeAssistant) -> dict:
    store: Store[dict] = Store(hass, _AUTH_STORE_VERSION, _AUTH_STORE_KEY)
    data = await store.async_load()
    if isinstance(data, dict):
        return data
    return {}


async def _save_cloud_debug(hass: HomeAssistant, payload: dict) -> None:
    store: Store[dict] = Store(hass, _DEBUG_STORE_VERSION, _DEBUG_STORE_KEY)
    await store.async_save(payload)


async def _async_handle_debug_cloud_device(call: ServiceCall) -> None:
    hass = call.hass
    auth = await _load_panel_auth(hass)
    device_id = str(call.data.get("device_id") or "").strip()
    access_id = str(call.data.get("access_id") or auth.get("access_id") or "").strip()
    access_secret = str(call.data.get("access_secret") or auth.get("access_secret") or "").strip()
    region = str(call.data.get("region") or auth.get("region") or "eu").strip()

    if not device_id:
        raise ValueError("device_id is required")
    if not access_id or not access_secret:
        raise ValueError("access_id/access_secret are required (or save auth in panel)")

    try:
        payload = await debug_cloud_device(
            hass,
            access_id=access_id,
            access_secret=access_secret,
            region=region,
            device_id=device_id,
        )
    except CloudServiceError as err:
        raise ValueError(f"{err.code}: {err.message}") from err

    await _save_cloud_debug(hass, payload)
    pretty = json.dumps(payload, ensure_ascii=False, indent=2)
    _LOGGER.info(
        "Cloud debug payload for %s saved to .storage key '%s':\n%s",
        device_id,
        _DEBUG_STORE_KEY,
        pretty,
    )


def _cleanup_legacy_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    data: dict,
    options: dict,
) -> None:
    effective = dict(data)
    profile_override = str(options.get("device_profile") or "auto").strip()
    if profile_override and profile_override != "auto":
        effective["profile"] = profile_override
    profile = resolve_profile(effective)
    if profile != "breezer":
        return

    device_id = str(data.get("device_id") or "").strip()
    if not device_id:
        return

    stale_unique_ids = {
        f"{device_id}-switch-16",  # old backlight for relay profile
        f"{device_id}-select-14",  # old power-on select for relay profile
    }

    registry = er.async_get(hass)
    for entity_entry in list(er.async_entries_for_config_entry(registry, entry.entry_id)):
        if entity_entry.unique_id in stale_unique_ids:
            registry.async_remove(entity_entry.entity_id)
