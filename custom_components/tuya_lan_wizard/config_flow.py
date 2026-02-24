from __future__ import annotations

import json
import uuid
from dataclasses import replace
import logging
import inspect

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry

from .const import DOMAIN
from .models.draft_device import DraftDevice
from .panel import async_setup_panel
from .services.cloud_service import CloudDevice, CloudServiceError, list_cloud_devices
from .services.host_cache_service import load_host_cache, save_host_cache
from .services.host_resolver_service import resolve_host_by_mac, resolve_host_for_device
from .services.probe_service import probe_device
from .services.validation_service import ValidationError, validate_draft

_LOGGER = logging.getLogger(__name__)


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
OPT_DEVICE_PROFILE = "device_profile"
FIELD_BACK_TO_MENU = "back_to_menu"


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
        self._scan_subnets: str = ""
        self._host_cache_loaded = False
        self._host_cache: dict[str, str] = {}
        self._cloud_devices: list[CloudDevice] = []
        self._cloud_selected: CloudDevice | None = None
        self._cloud_selected_ids: list[str] = []
        self._batch_added: int = 0
        self._batch_skipped: int = 0
        self._batch_failed: int = 0
        self._batch_details: list[str] = []
        self._batch_needs_host_ids: list[str] = []
        self._batch_missing_key_ids: list[str] = []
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
        try:
            await async_setup_panel(self.hass)
        except Exception:
            _LOGGER.exception("Failed to setup Tuya LAN Wizard custom panel")
        return self.async_show_menu(
            step_id="user",
            menu_options=["manual", "cloud_auth"],
        )

    async def async_step_import(self, user_input=None):
        """Non-interactive import path used by panel/websocket."""
        if user_input is None:
            return self.async_abort(reason="invalid_import_data")

        draft = DraftDevice(
            host=str(user_input.get("host") or ""),
            device_id=str(user_input.get("device_id") or ""),
            local_key=str(user_input.get("local_key") or ""),
            port=int(user_input.get("port") or 6668),
            protocol_version=str(user_input.get("protocol_version") or "auto"),
            name=(str(user_input.get("name") or "").strip() or None),
        )
        try:
            self._draft = validate_draft(draft)
        except ValidationError:
            return self.async_abort(reason="invalid_import_data")

        if self._entry_exists_for_device(self._draft.device_id):
            return self.async_abort(reason="already_configured")

        result = await probe_device(self.hass, self._draft)
        if not result.reachable:
            return self.async_abort(reason="cannot_connect")

        await self._remember_host(self._draft.device_id, self._draft.host)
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
            "product_key": str(user_input.get("product_key") or "").strip() or None,
            "category": str(user_input.get("category") or "").strip() or None,
            "profile": str(user_input.get("profile") or "").strip() or None,
            "cloud_codes": sorted(
                {
                    str(code).strip()
                    for code in (user_input.get("cloud_codes") or [])
                    if str(code).strip()
                }
            ),
        }
        return self.async_create_entry(
            title=self._draft.name or self._draft.device_id,
            data=entry_data,
        )

    async def async_step_cloud_auth(self, user_input=None):
        """Cloud auth and device list fetch."""
        errors: dict[str, str] = {}
        await self._ensure_host_cache_loaded()
        schema = vol.Schema(
            {
                vol.Required("access_id"): str,
                vol.Required("access_secret"): str,
                vol.Required("region", default="eu"): vol.In(["eu", "us", "cn", "in"]),
                vol.Optional("try_fetch_keys", default=True): bool,
                vol.Optional(FIELD_BACK_TO_MENU, default=False): bool,
            }
        )

        if user_input is not None:
            if user_input.get(FIELD_BACK_TO_MENU):
                return await self.async_step_user()
            access_id = user_input["access_id"].strip()
            access_secret = user_input["access_secret"].strip()
            region = user_input["region"].strip()
            try_fetch_keys = bool(user_input.get("try_fetch_keys", True))

            if not access_id or not access_secret:
                errors["base"] = "invalid_auth"
            else:
                try:
                    result = await list_cloud_devices(
                        self.hass,
                        access_id=access_id,
                        access_secret=access_secret,
                        region=region,
                        enrich_local_keys=try_fetch_keys,
                    )
                except CloudServiceError as e:
                    errors["base"] = e.code
                else:
                    if not result.devices:
                        errors["base"] = "no_devices"
                    else:
                        self._cloud_devices = self._apply_host_cache(result.devices)
                        self._cloud_selected = None
                        return await self.async_step_cloud_select()

        return self.async_show_form(
            step_id="cloud_auth",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_cloud_select(self, user_input=None):
        """Pick multiple devices from cloud list."""
        from homeassistant.helpers import selector

        errors: dict[str, str] = {}
        devices = self._cloud_devices or []
        options = []
        for d in devices:
            key_mark = "key=yes" if d.local_key else "key=no"
            label = f"{d.name or '-'} | {d.device_id} | ip={d.host or '-'} | {key_mark}"
            options.append(selector.SelectOptionDict(value=d.device_id, label=label))

        if user_input is not None:
            if user_input.get(FIELD_BACK_TO_MENU):
                return await self.async_step_user()
            picked_ids = user_input.get("device_ids")
            if not picked_ids:
                errors["base"] = "cloud_select_failed"
                return self.async_show_form(
                    step_id="cloud_select",
                    data_schema=schema,
                    errors=errors,
                )
            self._cloud_selected_ids = list(picked_ids)
            return await self.async_step_cloud_edit_selected()

        schema = vol.Schema(
            {
                vol.Optional("device_ids"): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options, multiple=True)
                ),
                vol.Optional(FIELD_BACK_TO_MENU, default=False): bool,
            }
        )
        return self.async_show_form(
            step_id="cloud_select",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_cloud_edit_selected(self, user_input=None):
        """Edit multiple devices before probe/save."""
        from homeassistant.helpers import selector

        errors: dict[str, str] = {}
        selected = [d for d in self._cloud_devices if d.device_id in self._cloud_selected_ids]
        if not selected:
            errors["base"] = "cloud_select_failed"
            return await self.async_step_cloud_select()

        description_lines = []
        for idx, dev in enumerate(selected, start=1):
            key_mark = "key=yes" if dev.local_key else "key=no"
            description_lines.append(
                f"{idx}. {dev.name or '-'} | {dev.device_id} | ip={dev.host or '-'} | {key_mark}"
            )
        description = "\\n".join(description_lines)

        schema_dict: dict = {vol.Optional(FIELD_BACK_TO_MENU, default=False): bool}
        for idx, dev in enumerate(selected, start=1):
            schema_dict[vol.Optional(self._edit_field_key(dev, idx, "host"), default=dev.host or "")] = str
            schema_dict[vol.Optional(self._edit_field_key(dev, idx, "local_key"), default=dev.local_key or "")] = str
            schema_dict[vol.Optional(self._edit_field_key(dev, idx, "name"), default=dev.name or "")] = str
            schema_dict[vol.Optional(self._edit_field_key(dev, idx, "port"), default=6668)] = int
            schema_dict[vol.Optional(self._edit_field_key(dev, idx, "protocol"), default="auto")] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=["auto", "3.3", "3.4", "3.5"],
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )

        schema = vol.Schema(schema_dict)

        if user_input is not None:
            if user_input.get(FIELD_BACK_TO_MENU):
                return await self.async_step_user()

            added = 0
            skipped = 0
            failed = 0
            details: list[str] = []

            for idx, dev in enumerate(selected, start=1):
                host = (user_input.get(self._edit_field_key(dev, idx, "host")) or "").strip()
                local_key = (user_input.get(self._edit_field_key(dev, idx, "local_key")) or "").strip()
                name = (user_input.get(self._edit_field_key(dev, idx, "name")) or "").strip() or dev.name
                port = int(user_input.get(self._edit_field_key(dev, idx, "port")) or 6668)
                protocol = (user_input.get(self._edit_field_key(dev, idx, "protocol")) or "auto").strip()

                if self._entry_exists_for_device(dev.device_id):
                    skipped += 1
                    details.append(f"{dev.device_id}: already_exists")
                    continue

                try:
                    draft = validate_draft(
                        DraftDevice(
                            host=host,
                            device_id=dev.device_id,
                            local_key=local_key,
                            port=port,
                            protocol_version=protocol,
                            name=name,
                        )
                    )
                except ValidationError:
                    skipped += 1
                    details.append(f"{dev.device_id}: missing_host_or_key")
                    continue

                result = await probe_device(self.hass, draft)
                if not result.reachable:
                    failed += 1
                    details.append(f"{dev.device_id}: {result.error or 'cannot_connect'}")
                    continue

                await self._add_entry_from_probe(
                    draft,
                    result,
                    product_key=dev.product_key,
                    category=dev.category,
                    cloud_codes=dev.status_codes,
                )
                await self._remember_host(draft.device_id, draft.host)
                added += 1
                details.append(f"{dev.device_id}: added")

            self._batch_added = added
            self._batch_skipped = skipped
            self._batch_failed = failed
            self._batch_details = details
            return await self.async_step_cloud_batch_result()

        return self.async_show_form(
            step_id="cloud_edit_selected",
            data_schema=schema,
            errors=errors,
            description_placeholders={"list": description},
        )

    def _edit_field_key(self, dev: CloudDevice, idx: int, field: str) -> str:
        name = (dev.name or "-").strip()
        return f"{idx}. {name} | {dev.device_id} | {field}"

    async def async_step_cloud_batch(self, user_input=None):
        """Batch import all possible cloud devices."""
        del user_input
        self._batch_added = 0
        self._batch_skipped = 0
        self._batch_failed = 0
        self._batch_details = []
        self._batch_needs_host_ids = []
        self._batch_missing_key_ids = []

        try:
            for device in self._cloud_devices:
                try:
                    if self._entry_exists_for_device(device.device_id):
                        self._batch_skipped += 1
                        self._batch_details.append(f"{device.device_id}: already_exists")
                        continue

                    draft = self._build_cloud_auto_draft(device)
                    if draft is None and device.mac:
                        host_by_mac = resolve_host_by_mac(
                            device_mac=device.mac,
                            subnets=self._scan_subnets,
                        )
                        if host_by_mac:
                            device = replace(device, host=host_by_mac)
                            await self._remember_host(device.device_id, host_by_mac)
                            draft = self._build_cloud_auto_draft(device)

                    if draft is None and device.local_key:
                        resolved_host = await resolve_host_for_device(
                            self.hass,
                            device_id=device.device_id,
                            local_key=device.local_key,
                            port=6668,
                            subnets=self._scan_subnets,
                        )
                        if resolved_host:
                            device = replace(device, host=resolved_host)
                            await self._remember_host(device.device_id, resolved_host)
                            draft = self._build_cloud_auto_draft(device)

                    if draft is None:
                        self._batch_skipped += 1
                        self._batch_details.append(f"{device.device_id}: missing_host_or_key")
                        if device.local_key:
                            self._batch_needs_host_ids.append(device.device_id)
                        else:
                            self._batch_missing_key_ids.append(device.device_id)
                        continue

                    result = await probe_device(self.hass, draft)
                    if not result.reachable:
                        self._batch_failed += 1
                        err = result.error or "cannot_connect"
                        self._batch_details.append(f"{device.device_id}: {err}")
                        continue

                    await self._add_entry_from_probe(
                        draft,
                        result,
                        product_key=device.product_key,
                        category=device.category,
                        cloud_codes=device.status_codes,
                    )
                    await self._remember_host(draft.device_id, draft.host)
                    self._batch_added += 1
                    self._batch_details.append(f"{device.device_id}: added")
                except Exception as per_device_error:
                    self._batch_failed += 1
                    err_msg = str(per_device_error).strip()
                    if err_msg:
                        err_msg = err_msg[:120]
                    self._batch_details.append(
                        f"{device.device_id}: exception:{type(per_device_error).__name__}"
                        + (f":{err_msg}" if err_msg else "")
                    )
                    _LOGGER.exception(
                        "Batch import failed for device %s", device.device_id
                    )
        except Exception as batch_error:
            self._batch_failed += 1
            batch_msg = str(batch_error).strip()
            if batch_msg:
                batch_msg = batch_msg[:120]
            self._batch_details.append(
                f"batch_exception:{type(batch_error).__name__}"
                + (f":{batch_msg}" if batch_msg else "")
            )
            _LOGGER.exception("Batch import failed unexpectedly")

        if self._batch_needs_host_ids:
            return await self.async_step_cloud_fill_hosts()
        return await self.async_step_cloud_batch_result()

    async def async_step_cloud_fill_hosts(self, user_input=None):
        """Bulk fill LAN hosts for devices that already have local_key."""
        errors: dict[str, str] = {}
        seed = "\n".join(f"{device_id}=" for device_id in self._batch_needs_host_ids[:200])
        candidates_seed = self._scan_subnets or ""
        schema = vol.Schema(
            {
                vol.Required("host_map", default=seed): str,
                vol.Optional("host_candidates", default=candidates_seed): str,
                vol.Optional(FIELD_BACK_TO_MENU, default=False): bool,
            }
        )

        if user_input is not None:
            if user_input.get(FIELD_BACK_TO_MENU):
                return await self.async_step_user()

            mapping = self._parse_host_map(user_input.get("host_map") or "")
            candidate_hosts = self._parse_candidate_hosts(user_input.get("host_candidates") or "")
            if not mapping and not candidate_hosts:
                errors["base"] = "invalid_host_input"
            else:
                used_candidates: set[str] = set()
                for device_id in self._batch_needs_host_ids:
                    device = next((d for d in self._cloud_devices if d.device_id == device_id), None)
                    if not device or not device.local_key:
                        continue
                    if self._entry_exists_for_device(device_id):
                        continue

                    host = mapping.get(device_id)
                    if not host and candidate_hosts:
                        host = await self._resolve_from_candidate_hosts(
                            device=device,
                            hosts=[h for h in candidate_hosts if h not in used_candidates],
                        )
                        if host:
                            used_candidates.add(host)
                    if not host:
                        continue

                    try:
                        draft = validate_draft(
                            DraftDevice(
                                host=host,
                                device_id=device_id,
                                local_key=device.local_key,
                                port=6668,
                                protocol_version="auto",
                                name=device.name,
                            )
                        )
                    except ValidationError:
                        self._batch_failed += 1
                        self._batch_details.append(f"{device_id}: invalid_host")
                        continue

                    result = await probe_device(self.hass, draft)
                    if not result.reachable:
                        self._batch_failed += 1
                        err = result.error or "cannot_connect"
                        self._batch_details.append(f"{device_id}: {err}")
                        continue

                    await self._add_entry_from_probe(
                        draft,
                        result,
                        product_key=device.product_key,
                        category=device.category,
                        cloud_codes=device.status_codes,
                    )
                    await self._remember_host(device_id, draft.host)
                    self._batch_added += 1
                    self._batch_details.append(f"{device_id}: added")

                return await self.async_step_cloud_batch_result()

        description_placeholders = {
            "needs_host": str(len(self._batch_needs_host_ids)),
            "missing_key": str(len(self._batch_missing_key_ids)),
        }
        return self.async_show_form(
            step_id="cloud_fill_hosts",
            data_schema=schema,
            errors=errors,
            description_placeholders=description_placeholders,
        )

    async def async_step_cloud_batch_result(self, user_input=None):
        if user_input is not None:
            return await self.async_step_user()

        summary = (
            f"added={self._batch_added}, "
            f"skipped={self._batch_skipped}, "
            f"failed={self._batch_failed}"
        )
        details = "; ".join(self._batch_details[:20]) or "-"

        schema = vol.Schema({vol.Required(FIELD_BACK_TO_MENU, default=True): bool})
        return self.async_show_form(
            step_id="cloud_batch_result",
            data_schema=schema,
            description_placeholders={
                "summary": summary,
                "details": details,
            },
        )

    def _parse_host_map(self, text: str) -> dict[str, str]:
        """Parse mapping from JSON object or lines 'device_id=ip' / 'device_id,ip'."""
        text = text.strip()
        if not text:
            return {}

        # JSON object mode
        if text.startswith("{"):
            try:
                data = json.loads(text)
            except Exception:
                return {}
            if not isinstance(data, dict):
                return {}
            result: dict[str, str] = {}
            for k, v in data.items():
                if not isinstance(k, str):
                    continue
                result[k.strip()] = str(v).strip()
            return result

        # Line mode
        result: dict[str, str] = {}
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            device_id = ""
            host = ""
            if "=" in line:
                device_id, host = line.split("=", 1)
            elif "," in line:
                device_id, host = line.split(",", 1)
            else:
                continue
            device_id = device_id.strip()
            host = host.strip()
            if device_id and host:
                result[device_id] = host
        return result

    def _parse_candidate_hosts(self, text: str) -> list[str]:
        """Parse host list from CSV/lines and x.x.x.a-b ranges."""
        raw_tokens = []
        for line in text.replace(";", ",").splitlines():
            raw_tokens.extend(part.strip() for part in line.split(","))

        hosts: list[str] = []
        seen: set[str] = set()
        for token in raw_tokens:
            if not token:
                continue
            # CIDR notations are accepted as hint and expanded to /24 host range only for common case.
            if "/" in token:
                try:
                    import ipaddress

                    net = ipaddress.ip_network(token, strict=False)
                except ValueError:
                    continue
                for ip in net.hosts():
                    host = str(ip)
                    if host not in seen:
                        seen.add(host)
                        hosts.append(host)
                continue

            # Last-octet range: 192.168.1.10-192.168.1.80 or 192.168.1.10-80
            if "-" in token and token.count(".") >= 3:
                left, right = token.split("-", 1)
                left = left.strip()
                right = right.strip()
                left_parts = left.split(".")
                if len(left_parts) == 4:
                    base = ".".join(left_parts[:3])
                    try:
                        start = int(left_parts[3])
                        end = int(right.split(".")[-1])
                    except ValueError:
                        start = -1
                        end = -1
                    if 1 <= start <= 254 and 1 <= end <= 254:
                        lo = min(start, end)
                        hi = max(start, end)
                        for octet in range(lo, hi + 1):
                            host = f"{base}.{octet}"
                            if host not in seen:
                                seen.add(host)
                                hosts.append(host)
                        continue

            # Single host
            try:
                import ipaddress

                ip = ipaddress.ip_address(token)
            except ValueError:
                continue
            if ip.version == 4:
                host = str(ip)
                if host not in seen:
                    seen.add(host)
                    hosts.append(host)
        return hosts

    async def _resolve_from_candidate_hosts(self, *, device: CloudDevice, hosts: list[str]) -> str | None:
        for host in hosts[:512]:
            try:
                draft = validate_draft(
                    DraftDevice(
                        host=host,
                        device_id=device.device_id,
                        local_key=device.local_key or "",
                        port=6668,
                        protocol_version="auto",
                        name=device.name,
                    )
                )
            except ValidationError:
                continue
            result = await probe_device(self.hass, draft)
            if result.reachable:
                return host
        return None

    async def _refresh_cloud_hosts_from_scan(self) -> None:
        """Try to map LAN IPs by device_id from discovery scan."""
        from .services.scan_service import scan_devices

        try:
            scan = await scan_devices(self.hass)
        except Exception:
            return

        host_by_id: dict[str, str] = {}
        for item in scan.devices:
            if item.device_id:
                host_by_id[item.device_id] = item.host

        if not host_by_id:
            return

        await self._ensure_host_cache_loaded()
        cache_changed = False
        merged: list[CloudDevice] = []
        for device in self._cloud_devices:
            scan_host = host_by_id.get(device.device_id)
            if scan_host:
                merged.append(replace(device, host=scan_host))
                if self._host_cache.get(device.device_id) != scan_host:
                    self._host_cache[device.device_id] = scan_host
                    cache_changed = True
            else:
                merged.append(device)
        self._cloud_devices = merged
        if cache_changed:
            await save_host_cache(self.hass, self._host_cache)

    async def _ensure_host_cache_loaded(self) -> None:
        if self._host_cache_loaded:
            return
        self._host_cache = await load_host_cache(self.hass)
        self._host_cache_loaded = True

    def _apply_host_cache(self, devices: list[CloudDevice]) -> list[CloudDevice]:
        if not self._host_cache:
            return devices
        merged: list[CloudDevice] = []
        for device in devices:
            cached = self._host_cache.get(device.device_id)
            if cached and not device.host:
                merged.append(replace(device, host=cached))
            else:
                merged.append(device)
        return merged

    async def _remember_host(self, device_id: str, host: str) -> None:
        if not device_id or not host:
            return
        await self._ensure_host_cache_loaded()
        current = self._host_cache.get(device_id)
        if current == host:
            return
        self._host_cache[device_id] = host
        await save_host_cache(self.hass, self._host_cache)

    def _entry_exists_for_device(self, device_id: str) -> bool:
        if not device_id:
            return False
        for entry in self._async_current_entries():
            if str(entry.data.get("device_id") or "").strip() == device_id:
                return True
        return False

    async def _add_entry_from_probe(
        self,
        draft: DraftDevice,
        result,
        *,
        product_key: str | None = None,
        category: str | None = None,
        profile: str | None = None,
        cloud_codes: list[str] | None = None,
    ) -> None:
        protocol = (
            result.working_version
            if draft.protocol_version == "auto"
            else draft.protocol_version
        )
        entry_data = {
            "host": draft.host,
            "port": draft.port,
            "device_id": draft.device_id,
            "local_key": draft.local_key,
            "protocol_version": protocol,
            "dps": sorted(list((result.status or {}).get("dps", {}).keys())),
            "name": draft.name,
            "product_key": (product_key or "").strip() or None,
            "category": (category or "").strip() or None,
            "profile": (profile or "").strip() or None,
            "cloud_codes": sorted(
                {
                    str(code).strip()
                    for code in (cloud_codes or [])
                    if str(code).strip()
                }
            ),
        }
        entry_kwargs = {
            "version": 1,
            "minor_version": 1,
            "domain": DOMAIN,
            "title": draft.name or draft.device_id,
            "data": entry_data,
            "source": config_entries.SOURCE_USER,
            "options": {},
            "entry_id": uuid.uuid4().hex,
            "unique_id": None,
        }
        # HA ConfigEntry signature varies by version; fill new required kwargs when present.
        params = inspect.signature(ConfigEntry).parameters
        if "discovery_keys" in params:
            entry_kwargs["discovery_keys"] = {}
        if "subentries_data" in params:
            entry_kwargs["subentries_data"] = {}
        if "state" in params:
            # default state is acceptable; keep explicit kwargs minimal.
            pass

        entry = ConfigEntry(**entry_kwargs)
        await self.hass.config_entries.async_add(entry)

    def _build_cloud_auto_draft(self, device: CloudDevice) -> DraftDevice | None:
        """Return validated draft from cloud data if host/key are complete and LAN-safe."""
        if not device.host or not device.local_key:
            return None

        candidate = DraftDevice(
            host=device.host,
            device_id=device.device_id,
            local_key=device.local_key,
            port=6668,
            protocol_version="auto",
            name=device.name,
        )
        try:
            return validate_draft(candidate)
        except ValidationError:
            return None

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
                vol.Optional(FIELD_BACK_TO_MENU, default=False): bool,
            }
        )

        if user_input is not None:
            if user_input.get(FIELD_BACK_TO_MENU):
                return await self.async_step_user()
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
            if user_input.get(FIELD_BACK_TO_MENU):
                return await self.async_step_user()
            picked_host = user_input.get("host")
            if not picked_host:
                errors["base"] = "scan_pick_failed"
                return self.async_show_form(
                    step_id="scan",
                    data_schema=schema,
                    errors=errors,
                )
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
                vol.Optional("host"): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=select_options)
                ),
                vol.Optional(FIELD_BACK_TO_MENU, default=False): bool,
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
                vol.Optional(FIELD_BACK_TO_MENU, default=False): bool,
            }
        )

        if user_input is not None:
            if user_input.get(FIELD_BACK_TO_MENU):
                return await self.async_step_user()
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
        schema = vol.Schema(
            {
                vol.Required("host", default=""): str,
                vol.Required("device_id", default=""): str,
                vol.Required("local_key", default=""): str,
                vol.Optional("port", default=6668): int,
                vol.Optional("protocol_version", default="auto"): vol.In(
                    ["auto", "3.3", "3.4", "3.5"]
                ),
                vol.Optional("name"): str,
                vol.Optional(FIELD_BACK_TO_MENU, default=False): bool,
            }
        )

        if user_input is not None:
            if user_input.get(FIELD_BACK_TO_MENU):
                return await self.async_step_user()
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
            data_schema=schema,
            errors=errors,
        )

    async def async_step_confirm(self, user_input=None):
        """Confirm device and run read-only probe before saving."""
        assert self._draft is not None

        errors: dict[str, str] = {}
        schema = vol.Schema(
            {
                vol.Required("confirm", default=True): bool,
                vol.Optional(FIELD_BACK_TO_MENU, default=False): bool,
            }
        )

        if user_input is not None:
            if user_input.get(FIELD_BACK_TO_MENU):
                return await self.async_step_user()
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
                    await self._remember_host(self._draft.device_id, self._draft.host)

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
            data_schema=schema,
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
                vol.Optional(
                    OPT_DEVICE_PROFILE, default=opts.get(OPT_DEVICE_PROFILE, "auto")
                ): vol.In(["auto", "generic", "relay_3dp", "breezer"]),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
