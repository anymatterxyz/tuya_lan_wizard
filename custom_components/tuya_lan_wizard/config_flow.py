from __future__ import annotations

import json

import voluptuous as vol

from homeassistant import config_entries

from .const import DOMAIN
from .models.draft_device import DraftDevice
from .services.cloud_service import CloudDevice, CloudServiceError, list_cloud_devices
from .services.probe_service import probe_device
from .services.validation_service import ValidationError, validate_draft


STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required("host"): str,
        vol.Required("device_id"): str,
        vol.Required("local_key"): str,
        vol.Optional("port", default=6668): int,
        vol.Optional("protocol_version", default="auto"): vol.In(
            ["auto", "3.3", "3.4", "3.5"]
        ),
        vol.Optional("name"): str,
    }
)

STEP_CONFIRM_SCHEMA = vol.Schema({vol.Required("confirm", default=True): bool})

OPT_DP1_SWITCH = "create_dp1_switch"
OPT_DP14_SELECT = "create_dp14_select"
OPT_DP16_SWITCH = "create_dp16_switch"


def _short_json(obj) -> str:
    try:
        s = json.dumps(obj, ensure_ascii=False)
    except Exception:
        return "-"
    if len(s) > 180:
        return s[:180] + "..."
    return s


def _short(text: str | None, limit: int = 220) -> str:
    if not text:
        return "-"
    text = text.strip().replace("\n", " ")
    return text if len(text) <= limit else (text[:limit] + "...")


class TuyaLanWizardConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Tuya LAN Wizard."""

    VERSION = 1

    def __init__(self) -> None:
        self._scan_cache = None  # type: list | None
        self._cloud_devices: list[CloudDevice] = []
        self._cloud_selected: CloudDevice | None = None
        self._draft: DraftDevice | None = None
        self._probe_error: str | None = None
        self._probe_error_detail: str | None = None
        self._probe_version: str | None = None
        self._detected_version: str | None = None
        self._status_sample: str = "-"

    @staticmethod
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        return OptionsFlowHandler(config_entry)

    async def async_step_user(self, user_input=None):
        """Start: choose manual add or LAN scan."""
        return self.async_show_menu(
            step_id="user",
            menu_options=["manual", "scan", "cloud_auth"],
        )

    async def async_step_cloud_auth(self, user_input=None):
        """Cloud auth and device list fetch."""
        errors: dict[str, str] = {}
        schema = vol.Schema(
            {
                vol.Required("access_id"): str,
                vol.Required("access_secret"): str,
                vol.Required("region", default="eu"): vol.In(["eu", "us", "cn", "in"]),
            }
        )

        if user_input is not None:
            access_id = user_input["access_id"].strip()
            access_secret = user_input["access_secret"].strip()
            region = user_input["region"].strip()

            if not access_id or not access_secret:
                errors["base"] = "invalid_auth"
            else:
                try:
                    result = await list_cloud_devices(
                        self.hass,
                        access_id=access_id,
                        access_secret=access_secret,
                        region=region,
                    )
                except CloudServiceError as e:
                    errors["base"] = e.code
                else:
                    if not result.devices:
                        errors["base"] = "no_devices"
                    else:
                        self._cloud_devices = result.devices
                        self._cloud_selected = None
                        return await self.async_step_cloud_pick()

        return self.async_show_form(
            step_id="cloud_auth",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_cloud_pick(self, user_input=None):
        """Pick one device from cloud list."""
        from homeassistant.helpers import selector

        errors: dict[str, str] = {}
        devices = self._cloud_devices or []
        options = []
        for d in devices:
            label = f"{d.name or '-'} | {d.device_id} | ip={d.host or '-'}"
            options.append(selector.SelectOptionDict(value=d.device_id, label=label))

        if user_input is not None:
            picked_id = user_input["device_id"]
            picked = next((d for d in devices if d.device_id == picked_id), None)
            if picked is None:
                errors["base"] = "cloud_pick_failed"
            else:
                self._cloud_selected = picked
                return await self.async_step_cloud_edit()

        schema = vol.Schema(
            {
                vol.Required("device_id"): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options)
                )
            }
        )
        return self.async_show_form(
            step_id="cloud_pick",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_cloud_edit(self, user_input=None):
        """Edit cloud-derived fields before validation/probe."""
        assert self._cloud_selected is not None
        device = self._cloud_selected
        errors: dict[str, str] = {}

        schema = vol.Schema(
            {
                vol.Required("host", default=device.host or ""): str,
                vol.Required("local_key", default=device.local_key or ""): str,
                vol.Optional("name", default=device.name or ""): str,
                vol.Optional("port", default=6668): int,
                vol.Optional("protocol_version", default="auto"): vol.In(
                    ["auto", "3.3", "3.4", "3.5"]
                ),
            }
        )

        if user_input is not None:
            draft = DraftDevice(
                host=user_input["host"],
                device_id=device.device_id,
                local_key=user_input["local_key"],
                port=user_input.get("port", 6668),
                protocol_version=user_input.get("protocol_version", "auto"),
                name=(user_input.get("name") or device.name),
            )
            try:
                self._draft = validate_draft(draft)
            except ValidationError as e:
                errors[e.field] = e.message
            else:
                self._probe_error = None
                self._probe_error_detail = None
                self._probe_version = None
                self._detected_version = None
                self._status_sample = "-"
                return await self.async_step_confirm()

        description_placeholders = {
            "device_id": device.device_id,
            "cloud_ip": device.host or "-",
            "product_key": device.product_key or "-",
            "category": device.category or "-",
        }

        return self.async_show_form(
            step_id="cloud_edit",
            data_schema=schema,
            errors=errors,
            description_placeholders=description_placeholders,
        )

    async def async_step_scan(self, user_input=None):
        """Scan LAN and let user pick a device (host + device_id)."""
        from .services.scan_service import scan_devices

        errors: dict[str, str] = {}

        if self._scan_cache is None:
            scan = await scan_devices(self.hass)
            self._scan_cache = scan.devices

        devices = self._scan_cache or []

        options = {}
        for d in devices:
            label = f"{d.host} | {d.device_id or '-'} | v={d.version or '-'}"
            options[d.host] = label

        if user_input is not None:
            picked_host: str = user_input["host"]
            picked = next((d for d in devices if d.host == picked_host), None)

            if not picked or not picked.device_id:
                errors["base"] = "scan_pick_failed"
            else:
                self._draft = DraftDevice(
                    host=picked.host,
                    device_id=picked.device_id,
                    local_key="",
                    port=6668,
                    protocol_version=picked.version or "auto",
                    name=None,
                )
                return await self.async_step_key()

        from homeassistant.helpers import selector

        select_options = [
            selector.SelectOptionDict(value=host, label=label)
            for host, label in options.items()
        ]

        schema = vol.Schema(
            {
                vol.Required("host"): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=select_options)
                )
            }
        )

        return self.async_show_form(
            step_id="scan",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_key(self, user_input=None):
        """Ask for local_key (and optional name) after selecting device from scan."""
        assert self._draft is not None

        errors: dict[str, str] = {}

        schema = vol.Schema(
            {
                vol.Required("local_key"): str,
                vol.Optional("name"): str,
                vol.Optional("port", default=self._draft.port): int,
                vol.Optional(
                    "protocol_version", default=self._draft.protocol_version
                ): vol.In(["auto", "3.3", "3.4", "3.5"]),
            }
        )

        if user_input is not None:
            draft = DraftDevice(
                host=self._draft.host,
                device_id=self._draft.device_id,
                local_key=user_input["local_key"],
                port=user_input.get("port", self._draft.port),
                protocol_version=user_input.get(
                    "protocol_version", self._draft.protocol_version
                ),
                name=user_input.get("name"),
            )
            try:
                self._draft = validate_draft(draft)
            except ValidationError as e:
                errors[e.field] = e.message
            else:
                self._probe_error = None
                self._probe_error_detail = None
                self._probe_version = None
                self._detected_version = None
                self._status_sample = "-"
                return await self.async_step_confirm()

        return self.async_show_form(
            step_id="key",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_manual(self, user_input=None):
        """Manual entry: collect device data and validate (no network)."""
        errors: dict[str, str] = {}

        if user_input is not None:
            draft = DraftDevice(
                host=user_input["host"],
                device_id=user_input["device_id"],
                local_key=user_input["local_key"],
                port=user_input.get("port", 6668),
                protocol_version=user_input.get("protocol_version", "auto"),
                name=user_input.get("name"),
            )

            try:
                self._draft = validate_draft(draft)
            except ValidationError as e:
                errors[e.field] = e.message
            else:
                self._probe_error = None
                self._probe_error_detail = None
                self._probe_version = None
                self._detected_version = None
                self._status_sample = "-"
                return await self.async_step_confirm()

        return self.async_show_form(
            step_id="manual",
            data_schema=STEP_USER_SCHEMA,
            errors=errors,
        )

    async def async_step_confirm(self, user_input=None):
        """Confirm device and run read-only probe before saving."""
        assert self._draft is not None

        errors: dict[str, str] = {}

        if user_input is not None:
            if user_input.get("confirm") is True:
                result = await probe_device(self.hass, self._draft)

                if not result.reachable:
                    self._probe_error = result.error or "cannot_connect"
                    self._probe_error_detail = result.error_detail or "-"
                    self._probe_version = None
                    self._detected_version = None
                    self._status_sample = "-"
                    errors["base"] = "cannot_connect"
                else:
                    self._probe_error = None
                    self._probe_error_detail = None
                    self._probe_version = result.working_version
                    self._detected_version = result.detected_version
                    self._status_sample = _short_json(result.status)

                    entry_data = {
                        "host": self._draft.host,
                        "port": self._draft.port,
                        "device_id": self._draft.device_id,
                        "local_key": self._draft.local_key,
                        "protocol_version": (
                            result.working_version
                            if self._draft.protocol_version == "auto"
                            else self._draft.protocol_version
                        ),
                        "dps": sorted(list((result.status or {}).get("dps", {}).keys())),
                        "name": self._draft.name,
                    }
                    return self.async_create_entry(
                        title=self._draft.name or self._draft.device_id,
                        data=entry_data,
                    )

            return self.async_abort(reason="user_abort")

        description_placeholders = {
            "host": f"{self._draft.host}:{self._draft.port}",
            "device_id": self._draft.device_id,
            "protocol": self._draft.protocol_version,
            "probe_version": self._probe_version or "-",
            "detected_version": self._detected_version or "-",
            "status_sample": self._status_sample or "-",
            "probe_error": self._probe_error or "-",
            "error_detail": _short(self._probe_error_detail),
        }

        return self.async_show_form(
            step_id="confirm",
            data_schema=STEP_CONFIRM_SCHEMA,
            errors=errors,
            description_placeholders=description_placeholders,
        )


class OptionsFlowHandler(config_entries.OptionsFlow):
    def __init__(self, entry: config_entries.ConfigEntry) -> None:
        self.entry = entry

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        opts = self.entry.options or {}
        schema = vol.Schema(
            {
                vol.Optional(
                    OPT_DP1_SWITCH, default=opts.get(OPT_DP1_SWITCH, True)
                ): bool,
                vol.Optional(
                    OPT_DP14_SELECT, default=opts.get(OPT_DP14_SELECT, True)
                ): bool,
                vol.Optional(
                    OPT_DP16_SWITCH, default=opts.get(OPT_DP16_SWITCH, True)
                ): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
