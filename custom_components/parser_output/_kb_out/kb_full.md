# База знаний
> Версия: 1
> Дата генерации: 2026-02-23
> Всего статей: 2

---

## Категория: Разное (misc)

### [] _index

**ID:** 
**Теги:** 

# Index

- Root: `C:/Users/baleev-a/PycharmProjects/tuya_lan_wizard/custom_components`
- Generated: `2026-02-23T00:08:30`
- Output: `parser_output/`
- Chunk size limit (chars): `80000`

## Chunks

- `chunk_001.md` (17 files)

## File → Chunk

| File | Chunk(s) |
|---|---|
| `tuya_lan_wizard/__init__.py` | `chunk_001.md` |
| `tuya_lan_wizard/config_flow.py` | `chunk_001.md` |
| `tuya_lan_wizard/const.py` | `chunk_001.md` |
| `tuya_lan_wizard/coordinator.py` | `chunk_001.md` |
| `tuya_lan_wizard/models/__init__.py` | `chunk_001.md` |
| `tuya_lan_wizard/models/draft_device.py` | `chunk_001.md` |
| `tuya_lan_wizard/select.py` | `chunk_001.md` |
| `tuya_lan_wizard/services/__init__.py` | `chunk_001.md` |
| `tuya_lan_wizard/services/probe_service.py` | `chunk_001.md` |
| `tuya_lan_wizard/services/scan_service.py` | `chunk_001.md` |
| `tuya_lan_wizard/services/validation_service.py` | `chunk_001.md` |
| `tuya_lan_wizard/switch.py` | `chunk_001.md` |
| `tuya_lan_wizard/tuya/__init__.py` | `chunk_001.md` |
| `tuya_lan_wizard/tuya/client.py` | `chunk_001.md` |
| `tuya_lan_wizard/tuya/errors.py` | `chunk_001.md` |
| `tuya_lan_wizard/tuya/probe.py` | `chunk_001.md` |
| `tuya_lan_wizard/tuya/scan.py` | `chunk_001.md` |

---
### [] chunk_001

**ID:** 
**Теги:** 

# GPT Code Chunk

- Root: `C:/Users/baleev-a/PycharmProjects/tuya_lan_wizard/custom_components`
- Generated: `2026-02-23T00:08:30`
- Max chars per chunk: `80000`


---
## FILE: `tuya_lan_wizard/__init__.py`
```python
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
```


---
## FILE: `tuya_lan_wizard/config_flow.py`
```python
from __future__ import annotations

import json
import voluptuous as vol

from homeassistant import config_entries

from .const import DOMAIN
from .models.draft_device import DraftDevice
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


def _short_json(obj) -> str:
    try:
        s = json.dumps(obj, ensure_ascii=False)
    except Exception:
        return "-"
    if len(s) > 180:
        return s[:180] + "…"
    return s


def _short(s: str | None, limit: int = 220) -> str:
    if not s:
        return "-"
    s = s.strip().replace("\n", " ")
    return s if len(s) <= limit else (s[:limit] + "…")


class TuyaLanWizardConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Tuya LAN Wizard."""

    VERSION = 1

    def __init__(self) -> None:
        self._scan_cache = None  # type: list | None
        self._draft: DraftDevice | None = None
        self._probe_error: str | None = None
        self._probe_error_detail: str | None = None
        self._probe_version: str | None = None
        self._detected_version: str | None = None
        self._status_sample: str = "-"

    async def async_step_user(self, user_input=None):
        """Start: choose manual add or LAN scan."""
        return self.async_show_menu(
            step_id="user",
            menu_options=["manual", "scan"],
        )

    async def async_step_scan(self, user_input=None):
        """Scan LAN and let user pick a device (host + device_id)."""
        from .services.scan_service import scan_devices

        errors: dict[str, str] = {}

        # Scan only once per flow session; reuse cached results on submit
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
                vol.Optional("protocol_version", default=self._draft.protocol_version): vol.In(
                    ["auto", "3.3", "3.4", "3.5"]
                ),
            }
        )

        if user_input is not None:
            draft = DraftDevice(
                host=self._draft.host,
                device_id=self._draft.device_id,
                local_key=user_input["local_key"],
                port=user_input.get("port", self._draft.port),
                protocol_version=user_input.get("protocol_version", self._draft.protocol_version),
                name=user_input.get("name"),
            )
            try:
                self._draft = validate_draft(draft)
            except ValidationError as e:
                errors[e.field] = e.message
            else:
                # proceed to confirm/probe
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
            else:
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

    from homeassistant import config_entries
    import voluptuous as vol

    # keys for options
    OPT_DP1_SWITCH = "create_dp1_switch"
    OPT_DP14_SELECT = "create_dp14_select"
    OPT_DP16_SWITCH = "create_dp16_switch"

    class OptionsFlowHandler(config_entries.OptionsFlow):
        def __init__(self, entry: config_entries.ConfigEntry) -> None:
            self.entry = entry

        async def async_step_init(self, user_input=None):
            if user_input is not None:
                return self.async_create_entry(title="", data=user_input)

            # defaults
            opts = self.entry.options or {}
            schema = vol.Schema(
                {
                    vol.Optional(OPT_DP1_SWITCH, default=opts.get(OPT_DP1_SWITCH, True)): bool,
                    vol.Optional(OPT_DP14_SELECT, default=opts.get(OPT_DP14_SELECT, True)): bool,
                    vol.Optional(OPT_DP16_SWITCH, default=opts.get(OPT_DP16_SWITCH, True)): bool,
                }
            )
            return self.async_show_form(step_id="init", data_schema=schema)

    async def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        return OptionsFlowHandler(config_entry)
```


---
## FILE: `tuya_lan_wizard/const.py`
```python
DOMAIN = "tuya_lan_wizard"
```


---
## FILE: `tuya_lan_wizard/coordinator.py`
```python
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

_LOGGER = logging.getLogger(__name__)


class TuyaLanWizardCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Single updater per config entry. Reads status() and exposes dps cache."""

    def __init__(self, hass: HomeAssistant, *, device, lock, name: str) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=name,
            update_interval=timedelta(seconds=10),
        )
        self._device = device
        self._lock = lock

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            async with self._lock:
                st = await self.hass.async_add_executor_job(self._device.status)

            if not isinstance(st, dict):
                raise UpdateFailed(f"Bad status type: {type(st).__name__}")

            dps = st.get("dps")
            if not isinstance(dps, dict):
                raise UpdateFailed(f"Bad status shape: {st!r}")

            return {"status": st, "dps": dps}
        except Exception as e:
            raise UpdateFailed(str(e)) from e
```


---
## FILE: `tuya_lan_wizard/models/__init__.py`
```python

```


---
## FILE: `tuya_lan_wizard/models/draft_device.py`
```python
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
```


---
## FILE: `tuya_lan_wizard/select.py`
```python
from __future__ import annotations

from typing import Any
import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

OPT_DP14_SELECT = "create_dp14_select"
OPTIONS = ["off", "on", "memory"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    store = hass.data[DOMAIN][entry.entry_id]
    data = store["data"]
    opts = store["options"]
    coordinator = store["coordinator"]

    if not opts.get(OPT_DP14_SELECT, True):
        return

    async_add_entities([TuyaLanWizardDP14Select(hass, entry, coordinator, data)])


class TuyaLanWizardDP14Select(CoordinatorEntity, SelectEntity):
    _attr_has_entity_name = True
    _attr_options = OPTIONS

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, coordinator, data: dict[str, Any]) -> None:
        super().__init__(coordinator)
        self.hass = hass
        self.entry = entry
        self.data = data

        self.dev_id = data.get("device_id") or ""
        self.dp_id = 14

        self._attr_unique_id = f"{self.dev_id}-select-{self.dp_id}"
        self._attr_name = self.dev_id[-6:] + "_initial_state_dp" + str(self.dp_id)

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    @property
    def current_option(self) -> str | None:
        dps = (self.coordinator.data or {}).get("dps")
        if not isinstance(dps, dict):
            return None
        val = dps.get(str(self.dp_id))
        return str(val) if val is not None else None

    def _set_sync(self, option: str) -> None:
        store = self.hass.data[DOMAIN][self.entry.entry_id]
        dev = store["device"]

        if hasattr(dev, "set_value"):
            dev.set_value(self.dp_id, option)
            return
        if hasattr(dev, "set_status"):
            try:
                dev.set_status(option, switch=self.dp_id)
            except TypeError:
                dev.set_status(option, self.dp_id)
            return
        if hasattr(dev, "set_dp"):
            dev.set_dp(option, self.dp_id)
            return

        raise AttributeError("No supported set method on tinytuya.Device")

    async def async_select_option(self, option: str) -> None:
        store = self.hass.data[DOMAIN][self.entry.entry_id]
        lock = store["lock"]
        async with lock:
            await self.hass.async_add_executor_job(self._set_sync, option)
        await self.coordinator.async_request_refresh()
```


---
## FILE: `tuya_lan_wizard/services/__init__.py`
```python

```


---
## FILE: `tuya_lan_wizard/services/probe_service.py`
```python
# services/probe_service.py
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..probe import probe_device as _probe_sync
from ..models.draft_device import DraftDevice


@dataclass(slots=True)
class ProbeResult:
    reachable: bool
    working_version: str | None
    detected_version: str | None
    status: dict[str, Any] | None
    error: str | None
    error_detail: str | None


def _run_probe(draft: DraftDevice) -> ProbeResult:
    pr = _probe_sync(
        device_id=(draft.device_id or "").strip(),
        host=(draft.host or "").strip(),
        local_key=(draft.local_key or "").strip(),
        port=int(draft.port),
        protocol_version=draft.protocol_version or "auto",
    )

    if pr.ok:
        return ProbeResult(
            reachable=True,
            working_version=pr.detected_version,
            detected_version=pr.detected_version,
            status=pr.status,
            error=None,
            error_detail=None,
        )

    return ProbeResult(
        reachable=False,
        working_version=None,
        detected_version=None,
        status=pr.status,
        error=pr.last_error or "cannot_connect",
        error_detail=pr.last_error_detail or "-",
    )


async def probe_device(hass, draft: DraftDevice) -> "ProbeResult":
    return await hass.async_add_executor_job(_run_probe, draft)
```


---
## FILE: `tuya_lan_wizard/services/scan_service.py`
```python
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
```


---
## FILE: `tuya_lan_wizard/services/validation_service.py`
```python
from __future__ import annotations

import ipaddress
from dataclasses import replace

from ..models.draft_device import DraftDevice


class ValidationError(Exception):
    """Raised when user input is invalid."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


def validate_draft(draft: DraftDevice) -> DraftDevice:
    """Validate and normalize a draft device. No network calls here."""
    host = draft.host.strip()

    if not host:
        raise ValidationError("host", "empty")

    # Allow "ip" or "ip:port"
    if ":" in host and host.count(":") == 1:
        ip_part, port_part = host.split(":")
        ip_part = ip_part.strip()
        port_part = port_part.strip()
        if not port_part.isdigit():
            raise ValidationError("host", "bad_port")
        port = int(port_part)
        host = ip_part
    else:
        port = draft.port

    try:
        ip = ipaddress.ip_address(host)
        # LAN-first: block non-private IPs by default
        if not ip.is_private:
            raise ValidationError("host", "not_private_ip")
    except ValueError as e:
        raise ValidationError("host", "bad_ip") from e

    if ip.version != 4:
        raise ValidationError("host", "ipv6_not_supported")

    if not (1 <= port <= 65535):
        raise ValidationError("port", "range")

    device_id = draft.device_id.strip()
    if len(device_id) < 6:
        raise ValidationError("device_id", "too_short")

    local_key = draft.local_key.strip()
    if len(local_key) < 8:
        raise ValidationError("local_key", "too_short")

    protocol = (draft.protocol_version or "auto").strip()
    if protocol not in {"auto", "3.3", "3.4", "3.5"}:
        raise ValidationError("protocol_version", "unsupported")

    name = draft.name.strip() if draft.name else None
    if name == "":
        name = None

    return DraftDevice(
        host=str(ip),
        device_id=device_id,
        local_key=local_key,
        port=port,
        protocol_version=protocol,
        name=name,
    )
```


---
## FILE: `tuya_lan_wizard/switch.py`
```python
from __future__ import annotations

from typing import Any
import logging

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

OPT_DP1_SWITCH = "create_dp1_switch"
OPT_DP16_SWITCH = "create_dp16_switch"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    store = hass.data[DOMAIN][entry.entry_id]
    data = store["data"]
    opts = store["options"]
    coordinator = store["coordinator"]

    entities: list[SwitchEntity] = []
    if opts.get(OPT_DP1_SWITCH, True):
        entities.append(TuyaLanWizardDPSwitch(hass, entry, coordinator, data, dp_id=1, suffix="main"))
    if opts.get(OPT_DP16_SWITCH, True):
        entities.append(TuyaLanWizardDPSwitch(hass, entry, coordinator, data, dp_id=16, suffix="backlight"))

    if entities:
        async_add_entities(entities)


class TuyaLanWizardDPSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, coordinator, data: dict[str, Any], dp_id: int, suffix: str) -> None:
        super().__init__(coordinator)
        self.hass = hass
        self.entry = entry
        self.data = data

        self.dev_id = data.get("device_id") or ""
        self.dp_id = int(dp_id)
        self.suffix = suffix

        self._attr_unique_id = f"{self.dev_id}-switch-{self.dp_id}"
        self._attr_name = self.dev_id[-6:] + f"_{suffix}_dp" + str(self.dp_id)

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    @property
    def is_on(self) -> bool | None:
        dps = (self.coordinator.data or {}).get("dps")
        if not isinstance(dps, dict):
            return None
        val = dps.get(str(self.dp_id))
        return bool(val) if val is not None else None

    def _set_sync(self, value: bool) -> None:
        store = self.hass.data[DOMAIN][self.entry.entry_id]
        dev = store["device"]

        if hasattr(dev, "set_value"):
            dev.set_value(self.dp_id, value)
            return
        if hasattr(dev, "set_status"):
            try:
                dev.set_status(value, switch=self.dp_id)
            except TypeError:
                dev.set_status(value, self.dp_id)
            return
        if hasattr(dev, "set_dp"):
            dev.set_dp(value, self.dp_id)
            return

        raise AttributeError("No supported set method on tinytuya.Device")

    async def async_turn_on(self, **kwargs: Any) -> None:
        store = self.hass.data[DOMAIN][self.entry.entry_id]
        lock = store["lock"]
        async with lock:
            await self.hass.async_add_executor_job(self._set_sync, True)
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        store = self.hass.data[DOMAIN][self.entry.entry_id]
        lock = store["lock"]
        async with lock:
            await self.hass.async_add_executor_job(self._set_sync, False)
        await self.coordinator.async_request_refresh()
```


---
## FILE: `tuya_lan_wizard/tuya/__init__.py`
```python

```


---
## FILE: `tuya_lan_wizard/tuya/client.py`
```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .errors import TuyaAuthFail, TuyaRefused, TuyaTimeout, TuyaUnknown, TuyaUnsupported


@dataclass(frozen=True, slots=True)
class TuyaStatus:
    raw: dict[str, Any]


class TuyaClient:
    """Thin sync client over tinytuya. Network only. No HA imports here."""

    def __init__(
        self,
        host: str,
        port: int,
        device_id: str,
        local_key: str,
        version: str | None = None,  # None => auto
    ) -> None:
        self._host = host
        self._port = port
        self._device_id = device_id
        self._local_key = local_key
        self._requested_version = (version or "auto").strip()

        try:
            import tinytuya  # type: ignore
        except Exception as e:
            raise TuyaUnsupported("tinytuya not available") from e

        # tinytuya API differs by version: try to pass port in ctor, fallback to attribute
        try:
            self._dev = tinytuya.Device(device_id, host, local_key, port=port)
        except TypeError:
            self._dev = tinytuya.Device(device_id, host, local_key)
            try:
                self._dev.port = port
            except Exception:
                pass

        # IMPORTANT:
        # If user asked "auto" => do NOT force set_version.
        # tinytuya will negotiate/handle it better for some devices.
        if self._requested_version != "auto":
            self._dev.set_version(float(self._requested_version))

        # Best-effort socket config
        try:
            self._dev.set_socketPersistent(False)
        except Exception:
            pass
        try:
            self._dev.set_socketRetryLimit(0)
        except Exception:
            pass
        try:
            self._dev.set_timeout(3)
        except Exception:
            pass
        try:
            self._dev.port = port
        except Exception:
            pass

    @property
    def detected_version(self) -> str | None:
        """Try to read negotiated/active version from tinytuya device object."""
        v = getattr(self._dev, "version", None)
        if v is None:
            return None
        try:
            # tinytuya typically stores float like 3.3
            return f"{float(v):.1f}"
        except Exception:
            return None

    def status(self) -> TuyaStatus:
        """Read-only status call."""
        try:
            data = self._dev.status()
            if not isinstance(data, dict):
                raise TuyaUnknown(f"Unexpected status type: {type(data)}")

            # tinytuya sometimes returns {'Error': '...'}
            if "Error" in data:
                msg = str(data.get("Error"))
                low = msg.lower()
                if "timeout" in low or "timed out" in low:
                    raise TuyaTimeout(msg)
                if "key" in low or "decrypt" in low or "crc" in low:
                    raise TuyaAuthFail(msg)
                raise TuyaUnknown(msg)

            return TuyaStatus(raw=data)

        except TuyaTimeout:
            raise
        except TuyaAuthFail:
            raise
        except OSError as e:
            raise TuyaRefused(str(e)) from e
        except Exception as e:
            msg = str(e)
            low = msg.lower()
            if "timed out" in low or "timeout" in low:
                raise TuyaTimeout(msg) from e
            if "decrypt" in low or "key" in low or "crc" in low:
                raise TuyaAuthFail(msg) from e
            raise TuyaUnknown(msg) from e
```


---
## FILE: `tuya_lan_wizard/tuya/errors.py`
```python
from __future__ import annotations


class TuyaLanError(Exception):
    """Base error for Tuya LAN Wizard."""


class TuyaTimeout(TuyaLanError):
    """Timeout talking to device."""


class TuyaAuthFail(TuyaLanError):
    """Auth/decrypt failed (wrong local_key / protocol mismatch)."""


class TuyaRefused(TuyaLanError):
    """Connection refused / port closed."""


class TuyaUnsupported(TuyaLanError):
    """Unsupported protocol / operation."""


class TuyaUnknown(TuyaLanError):
    """Fallback unknown error."""
```


---
## FILE: `tuya_lan_wizard/tuya/probe.py`
```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ProbeAttempt:
    requested_version: str  # "none" | "3.3" | "3.4" | "3.5"
    ok: bool
    err_code: str | None          # tinytuya dict["Err"] like "904"/"914"
    err_name: str | None          # tinytuya dict["Error"] text
    exception_type: str | None    # e.g. "TimeoutError"
    exception_msg: str | None     # e.g. "timed out"
    status_sample: str            # short sample for UI/debug


@dataclass(frozen=True, slots=True)
class ProbeResult:
    ok: bool
    detected_version: str | None          # what we believe works
    status: dict[str, Any] | None
    attempts: list[ProbeAttempt]
    last_error: str | None                # compact label
    last_error_detail: str | None         # human readable detail


def _status_sample(payload: Any) -> str:
    if isinstance(payload, dict):
        if "dps" in payload and isinstance(payload["dps"], dict):
            # show only first few keys to keep UI readable
            keys = list(payload["dps"].keys())[:6]
            return f"dps keys: {keys}"
        if "Error" in payload or "Err" in payload:
            return f"Err={payload.get('Err')} {payload.get('Error')}"
        return "dict"
    if payload is None:
        return "-"
    return type(payload).__name__


def _call_status(dev) -> Any:
    # Some classes have timeout setter; keep it best-effort and quiet.
    for fn in ("set_socketTimeout", "set_timeout", "setSocketTimeout"):
        if hasattr(dev, fn):
            try:
                getattr(dev, fn)(3)
            except Exception:
                pass
            break
    return dev.status()


def _attempt(device_id: str, host: str, local_key: str, port: int, version: str | None) -> tuple[bool, Any, ProbeAttempt]:
    import tinytuya  # type: ignore

    requested = "none" if version is None else version
    try:
        dev = tinytuya.Device(device_id, host, local_key)
        try:
            dev.port = port
        except Exception:
            pass

        if version is not None:
            try:
                dev.set_version(float(version))
            except Exception:
                # if tinytuya doesn't like it, we still try status()
                pass

        payload = _call_status(dev)

        if isinstance(payload, dict) and "dps" in payload:
            att = ProbeAttempt(
                requested_version=requested,
                ok=True,
                err_code=None,
                err_name=None,
                exception_type=None,
                exception_msg=None,
                status_sample=_status_sample(payload),
            )
            return True, payload, att

        # tinytuya often returns dict with Err/Error
        err_code = payload.get("Err") if isinstance(payload, dict) else None
        err_name = payload.get("Error") if isinstance(payload, dict) else None

        att = ProbeAttempt(
            requested_version=requested,
            ok=False,
            err_code=str(err_code) if err_code is not None else None,
            err_name=str(err_name) if err_name is not None else None,
            exception_type=None,
            exception_msg=None,
            status_sample=_status_sample(payload),
        )
        return False, payload, att

    except Exception as e:
        att = ProbeAttempt(
            requested_version=requested,
            ok=False,
            err_code=None,
            err_name=None,
            exception_type=type(e).__name__,
            exception_msg=str(e),
            status_sample="-",
        )
        return False, None, att


def probe_device(device_id: str, host: str, local_key: str, port: int, protocol_version: str) -> ProbeResult:
    attempts: list[ProbeAttempt] = []

    # auto = только явные версии, без tinytuya "none"
    versions: list[str]
    if protocol_version == "auto":
        versions = ["3.3", "3.4", "3.5"]
    else:
        versions = [protocol_version]

    last_payload: Any = None

    for v in versions:
        ok, payload, att = _attempt(device_id, host, local_key, port, v)
        attempts.append(att)
        last_payload = payload
        if ok:
            return ProbeResult(
                ok=True,
                detected_version=v,
                status=payload if isinstance(payload, dict) else None,
                attempts=attempts,
                last_error=None,
                last_error_detail=None,
            )

    last = attempts[-1] if attempts else None
    if last is None:
        return ProbeResult(ok=False, detected_version=None, status=None, attempts=[], last_error="TuyaUnknown", last_error_detail="No attempts")

    if last.exception_type:
        return ProbeResult(
            ok=False,
            detected_version=None,
            status=last_payload if isinstance(last_payload, dict) else None,
            attempts=attempts,
            last_error=last.exception_type,
            last_error_detail=last.exception_msg or "-",
        )

    err = last.err_code or "-"
    name = last.err_name or "TuyaError"
    detail = name if err == "-" else f"{name} (Err={err})"
    return ProbeResult(
        ok=False,
        detected_version=None,
        status=last_payload if isinstance(last_payload, dict) else None,
        attempts=attempts,
        last_error=name,
        last_error_detail=detail,
    )
```


---
## FILE: `tuya_lan_wizard/tuya/scan.py`
```python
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
```

---
