from __future__ import annotations

from typing import Any
import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .services.profile_service import (
    breezer_dp,
    friendly_entity_name,
    known_dps,
    profile_select_dps,
    resolve_profile,
)

_LOGGER = logging.getLogger(__name__)

OPT_DP14_SELECT = "create_dp14_select"
OPT_DEVICE_PROFILE = "device_profile"
OPTIONS = ["off", "on", "memory"]
COUNTDOWN_OPTIONS = ["cancel", "1h", "2h", "3h", "4h", "5h", "6h"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    store = hass.data[DOMAIN][entry.entry_id]
    data = store["data"]
    opts = store["options"]
    coordinator = store["coordinator"]
    effective_data = dict(data)
    profile_override = str(opts.get(OPT_DEVICE_PROFILE) or "auto").strip()
    if profile_override and profile_override != "auto":
        effective_data["profile"] = profile_override
    dps = known_dps(effective_data)
    has_known_dps = bool(dps)
    profile = resolve_profile(effective_data)
    allowed_select_dps = set(profile_select_dps(effective_data))
    _LOGGER.debug(
        "Select setup for %s: profile=%s allowed=%s known=%s",
        data.get("device_id"),
        profile,
        sorted(allowed_select_dps),
        sorted(dps),
    )

    if not opts.get(OPT_DP14_SELECT, True):
        return
    entities: list[SelectEntity] = []
    if 14 in allowed_select_dps and (not has_known_dps or 14 in dps):
        entities.append(TuyaLanWizardDP14Select(hass, entry, coordinator, data, profile=profile))

    if profile == "breezer":
        countdown_dp = breezer_dp("countdown_set")
        if countdown_dp:
            entities.append(
                TuyaLanWizardDPEnumSelect(
                    hass,
                    entry,
                    coordinator,
                    data,
                    dp_id=countdown_dp,
                    suffix="countdown",
                    options=COUNTDOWN_OPTIONS,
                    profile=profile,
                )
            )

    if entities:
        async_add_entities(entities)


class TuyaLanWizardDP14Select(CoordinatorEntity, SelectEntity):
    _attr_has_entity_name = True
    _attr_options = OPTIONS

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator,
        data: dict[str, Any],
        profile: str,
    ) -> None:
        super().__init__(coordinator)
        self.hass = hass
        self.entry = entry
        self.data = data

        self.dev_id = data.get("device_id") or ""
        self.dp_id = 14

        self._attr_unique_id = f"{self.dev_id}-select-{self.dp_id}"
        self._attr_name = (
            friendly_entity_name(profile, "select", self.dp_id)
            or self.dev_id[-6:] + "_initial_state_dp" + str(self.dp_id)
        )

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


class TuyaLanWizardDPEnumSelect(CoordinatorEntity, SelectEntity):
    _attr_has_entity_name = True

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator,
        data: dict[str, Any],
        *,
        dp_id: int,
        suffix: str,
        options: list[str],
        profile: str,
    ) -> None:
        super().__init__(coordinator)
        self.hass = hass
        self.entry = entry
        self.data = data
        self.dev_id = data.get("device_id") or ""
        self.dp_id = int(dp_id)
        self.suffix = suffix
        self._attr_options = list(options)
        self._attr_unique_id = f"{self.dev_id}-select-{self.dp_id}"
        self._attr_name = (
            friendly_entity_name(profile, "select", self.dp_id)
            or self.dev_id[-6:] + f"_{suffix}_dp" + str(self.dp_id)
        )

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    @property
    def current_option(self) -> str | None:
        dps = (self.coordinator.data or {}).get("dps")
        if not isinstance(dps, dict):
            return None
        val = dps.get(str(self.dp_id))
        if val is None:
            return None
        value = str(val)
        if value in self.options:
            return value
        return None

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
