from __future__ import annotations

from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .services.profile_service import breezer_dp, friendly_entity_name, resolve_profile

OPT_DEVICE_PROFILE = "device_profile"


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
    profile = resolve_profile(effective_data)

    # For breezer profile, represent main power as Fan for better HA UX.
    if profile != "breezer":
        return

    power_dp = breezer_dp("switch") or 1
    async_add_entities(
        [
            TuyaLanWizardBreezerFan(
                hass=hass,
                entry=entry,
                coordinator=coordinator,
                data=data,
                dp_id=power_dp,
                profile=profile,
            )
        ]
    )


class TuyaLanWizardBreezerFan(CoordinatorEntity, FanEntity):
    _attr_has_entity_name = True
    _attr_supported_features = FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF

    def __init__(
        self,
        *,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator,
        data: dict[str, Any],
        dp_id: int,
        profile: str,
    ) -> None:
        super().__init__(coordinator)
        self.hass = hass
        self.entry = entry
        self.data = data
        self.dev_id = data.get("device_id") or ""
        self.dp_id = int(dp_id)
        self._attr_unique_id = f"{self.dev_id}-fan-{self.dp_id}"
        self._attr_name = friendly_entity_name(profile, "switch", self.dp_id) or "Fan"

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

    async def async_turn_on(self, percentage: int | None = None, preset_mode: str | None = None, **kwargs: Any) -> None:
        del percentage, preset_mode, kwargs
        store = self.hass.data[DOMAIN][self.entry.entry_id]
        lock = store["lock"]
        async with lock:
            await self.hass.async_add_executor_job(self._set_sync, True)
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        del kwargs
        store = self.hass.data[DOMAIN][self.entry.entry_id]
        lock = store["lock"]
        async with lock:
            await self.hass.async_add_executor_job(self._set_sync, False)
        await self.coordinator.async_request_refresh()
