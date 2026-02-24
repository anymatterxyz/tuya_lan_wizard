from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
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
    if profile != "breezer":
        return

    reset_dp = breezer_dp("filter_reset")
    if not reset_dp:
        return

    async_add_entities(
        [
            TuyaLanWizardDPButton(
                hass=hass,
                entry=entry,
                coordinator=coordinator,
                data=data,
                dp_id=reset_dp,
                suffix="filter_reset",
                profile=profile,
            )
        ]
    )


class TuyaLanWizardDPButton(CoordinatorEntity, ButtonEntity):
    _attr_has_entity_name = True

    def __init__(
        self,
        *,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator,
        data: dict[str, Any],
        dp_id: int,
        suffix: str,
        profile: str,
    ) -> None:
        super().__init__(coordinator)
        self.hass = hass
        self.entry = entry
        self.data = data
        self.dev_id = data.get("device_id") or ""
        self.dp_id = int(dp_id)
        self._attr_unique_id = f"{self.dev_id}-button-{self.dp_id}"
        self._attr_name = (
            friendly_entity_name(profile, "button", self.dp_id)
            or self.dev_id[-6:] + f"_{suffix}_dp" + str(self.dp_id)
        )

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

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

    async def async_press(self) -> None:
        store = self.hass.data[DOMAIN][self.entry.entry_id]
        lock = store["lock"]
        async with lock:
            await self.hass.async_add_executor_job(self._set_sync, True)
        await self.coordinator.async_request_refresh()
