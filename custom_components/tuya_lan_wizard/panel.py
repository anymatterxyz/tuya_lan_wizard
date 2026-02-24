from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any

import voluptuous as vol

from aiohttp import web

from homeassistant import config_entries
from homeassistant.components import panel_custom, websocket_api
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component

from .const import DOMAIN
from .services.cloud_service import list_cloud_devices

PANEL_URL_PATH = "tuya-lan-wizard"
PANEL_COMPONENT_NAME = "tuya-lan-wizard-panel"
PANEL_JS_URL = "/api/tuya_lan_wizard/panel.js"

WS_LIST_CLOUD = "tuya_lan_wizard/panel/list_cloud"
WS_IMPORT_SELECTED = "tuya_lan_wizard/panel/import_selected"
WS_GET_SETTINGS = "tuya_lan_wizard/panel/get_settings"
WS_SAVE_SETTINGS = "tuya_lan_wizard/panel/save_settings"

_AUTH_STORE_VERSION = 1
_AUTH_STORE_KEY = f"{DOMAIN}_panel_auth"


class TuyaLanWizardPanelView(HomeAssistantView):
    url = PANEL_JS_URL
    name = "api:tuya_lan_wizard:panel_js"
    requires_auth = False

    def __init__(self) -> None:
        self._panel_js_path = Path(__file__).parent / "frontend" / "panel.js"

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        panel_js = await hass.async_add_executor_job(
            self._panel_js_path.read_text, "utf-8"
        )
        return web.Response(text=panel_js, content_type="application/javascript")


async def async_setup_panel(hass: HomeAssistant) -> None:
    """Register custom panel and websocket handlers."""
    domain_data = hass.data.setdefault(DOMAIN, {})

    # Make sure panel_custom is initialized before registering routes/panel.
    if "panel_custom" not in hass.config.components:
        ok = await async_setup_component(hass, "panel_custom", {})
        if not ok:
            raise RuntimeError("panel_custom component setup failed")

    if not domain_data.get("panel_view_setup"):
        hass.http.register_view(TuyaLanWizardPanelView())
        domain_data["panel_view_setup"] = True
    try:
        registration = panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL_PATH,
            webcomponent_name=PANEL_COMPONENT_NAME,
            sidebar_title="Tuya LAN Wizard",
            sidebar_icon="mdi:wizard-hat",
            module_url=PANEL_JS_URL,
            require_admin=False,
        )
        if inspect.isawaitable(registration):
            await registration
    except TypeError:
        # Compatibility fallback for older frontend signatures.
        registration = panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL_PATH,
            webcomponent_name=PANEL_COMPONENT_NAME,
            sidebar_title="Tuya LAN Wizard",
            sidebar_icon="mdi:wizard-hat",
            js_url=PANEL_JS_URL,
            require_admin=False,
        )
        if inspect.isawaitable(registration):
            await registration

    if not domain_data.get("panel_ws_setup"):
        websocket_api.async_register_command(hass, _ws_list_cloud)
        websocket_api.async_register_command(hass, _ws_import_selected)
        websocket_api.async_register_command(hass, _ws_get_settings)
        websocket_api.async_register_command(hass, _ws_save_settings)
        domain_data["panel_ws_setup"] = True
    domain_data["panel_setup"] = True


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_LIST_CLOUD,
        vol.Required("access_id"): str,
        vol.Required("access_secret"): str,
        vol.Required("region"): vol.In(["eu", "us", "cn", "in"]),
        vol.Optional("try_fetch_keys", default=True): bool,
    }
)
@websocket_api.async_response
async def _ws_list_cloud(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    auth = await _load_auth_settings(hass)
    access_id = msg["access_id"].strip() or auth.get("access_id", "")
    access_secret = msg["access_secret"].strip() or auth.get("access_secret", "")
    region = msg["region"].strip() or auth.get("region", "eu")
    try_fetch_keys = bool(msg.get("try_fetch_keys", True))

    try:
        result = await list_cloud_devices(
            hass,
            access_id=access_id,
            access_secret=access_secret,
            region=region,
            enrich_local_keys=try_fetch_keys,
        )
    except Exception as err:
        connection.send_error(msg["id"], "cloud_error", str(err))
        return

    await _save_auth_settings(
        hass,
        {
            "access_id": access_id,
            "access_secret": access_secret,
            "region": region,
            "try_fetch_keys": try_fetch_keys,
        },
    )

    payload = []
    for dev in result.devices:
        payload.append(
            {
                "device_id": dev.device_id,
                "name": dev.name or "",
                "local_key": dev.local_key or "",
                "host": dev.host or "",
                "product_key": dev.product_key or "",
                "category": dev.category or "",
                "status_codes": list(dev.status_codes),
                "port": 6668,
                "protocol": "auto",
                "selected": False,
            }
        )
    connection.send_result(msg["id"], {"devices": payload})


@websocket_api.websocket_command({vol.Required("type"): WS_GET_SETTINGS})
@websocket_api.async_response
async def _ws_get_settings(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    data = await _load_auth_settings(hass)
    connection.send_result(
        msg["id"],
        {
            "access_id": data.get("access_id", ""),
            "access_secret": data.get("access_secret", ""),
            "region": data.get("region", "eu"),
            "try_fetch_keys": bool(data.get("try_fetch_keys", True)),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_SAVE_SETTINGS,
        vol.Required("access_id"): str,
        vol.Required("access_secret"): str,
        vol.Required("region"): vol.In(["eu", "us", "cn", "in"]),
        vol.Optional("try_fetch_keys", default=True): bool,
    }
)
@websocket_api.async_response
async def _ws_save_settings(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    await _save_auth_settings(
        hass,
        {
            "access_id": msg["access_id"].strip(),
            "access_secret": msg["access_secret"].strip(),
            "region": msg["region"].strip(),
            "try_fetch_keys": bool(msg.get("try_fetch_keys", True)),
        },
    )
    connection.send_result(msg["id"], {"saved": True})


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_IMPORT_SELECTED,
        vol.Required("items"): list,
    }
)
@websocket_api.async_response
async def _ws_import_selected(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    items = msg["items"]
    added = 0
    skipped = 0
    failed = 0
    details: list[str] = []

    for item in items:
        if not isinstance(item, dict) or not item.get("selected"):
            continue

        device_id = str(item.get("device_id") or "").strip()
        if not device_id:
            skipped += 1
            details.append("missing_device_id")
            continue
        if _entry_exists_for_device(hass, device_id):
            skipped += 1
            details.append(f"{device_id}: already_exists")
            continue

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_IMPORT},
            data={
                "host": str(item.get("host") or "").strip(),
                "device_id": device_id,
                "local_key": str(item.get("local_key") or "").strip(),
                "port": int(item.get("port") or 6668),
                "protocol_version": str(item.get("protocol") or "auto"),
                "name": str(item.get("name") or "").strip() or None,
                "product_key": str(item.get("product_key") or "").strip() or None,
                "category": str(item.get("category") or "").strip() or None,
                "cloud_codes": list(item.get("status_codes") or []),
            },
        )

        result_type = str(result.get("type") or "")
        if result_type == "create_entry":
            added += 1
            details.append(f"{device_id}: added")
            continue

        if result_type == "abort":
            reason = str(result.get("reason") or "unknown")
            if reason in {"already_configured", "already_exists"}:
                skipped += 1
                details.append(f"{device_id}: already_exists")
            elif reason == "invalid_import_data":
                skipped += 1
                details.append(f"{device_id}: missing_host_or_key")
            else:
                failed += 1
                details.append(f"{device_id}: {reason}")
            continue

        if result_type == "form":
            failed += 1
            details.append(f"{device_id}: flow_form_unexpected")
            continue

        failed += 1
        details.append(f"{device_id}: unknown_result")

    connection.send_result(
        msg["id"],
        {
            "added": added,
            "skipped": skipped,
            "failed": failed,
            "details": details[:200],
        },
    )


def _entry_exists_for_device(hass: HomeAssistant, device_id: str) -> bool:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if str(entry.data.get("device_id") or "").strip() == device_id:
            return True
    return False


async def _load_auth_settings(hass: HomeAssistant) -> dict[str, Any]:
    store: Store[dict[str, Any]] = Store(hass, _AUTH_STORE_VERSION, _AUTH_STORE_KEY)
    data = await store.async_load()
    if not isinstance(data, dict):
        return {}
    return data


async def _save_auth_settings(hass: HomeAssistant, data: dict[str, Any]) -> None:
    store: Store[dict[str, Any]] = Store(hass, _AUTH_STORE_VERSION, _AUTH_STORE_KEY)
    await store.async_save(data)
