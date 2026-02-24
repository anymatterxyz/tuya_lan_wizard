from __future__ import annotations

from typing import Any
import logging

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .services.profile_service import (
    breezer_dp,
    friendly_entity_name,
    known_dps,
    profile_switch_dps,
    resolve_profile,
)

_LOGGER = logging.getLogger(__name__)

OPT_DP1_SWITCH = "create_dp1_switch"
OPT_DP16_SWITCH = "create_dp16_switch"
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
    dps = known_dps(effective_data)
    has_known_dps = bool(dps)
    profile = resolve_profile(effective_data)
    allowed_switch_dps = set(profile_switch_dps(effective_data))
    _LOGGER.debug(
        "Switch setup for %s: profile=%s allowed=%s known=%s",
        data.get("device_id"),
        profile,
        sorted(allowed_switch_dps),
        sorted(dps),
    )

    entities: list[SwitchEntity] = []
    create_power_switch = profile != "breezer"
    if (
        create_power_switch
        and 1 in allowed_switch_dps
        and opts.get(OPT_DP1_SWITCH, True)
        and (not has_known_dps or 1 in dps)
    ):
        entities.append(
            TuyaLanWizardDPSwitch(
                hass,
                entry,
                coordinator,
                data,
                dp_id=1,
                suffix="main",
                profile=profile,
            )
        )
    if (
        16 in allowed_switch_dps
        and opts.get(OPT_DP16_SWITCH, True)
        and (not has_known_dps or 16 in dps)
    ):
        entities.append(
            TuyaLanWizardDPSwitch(
                hass,
                entry,
                coordinator,
                data,
                dp_id=16,
                suffix="backlight",
                profile=profile,
            )
        )

    if profile == "breezer":
        anion_dp = breezer_dp("anion")
        heat_dp = breezer_dp("heat")
        if anion_dp:
            entities.append(
                TuyaLanWizardDPSwitch(
                    hass,
                    entry,
                    coordinator,
                    data,
                    dp_id=anion_dp,
                    suffix="anion",
                    profile=profile,
                )
            )
        if heat_dp:
            entities.append(
                TuyaLanWizardDPSwitch(
                    hass,
                    entry,
                    coordinator,
                    data,
                    dp_id=heat_dp,
                    suffix="heat",
                    profile=profile,
                )
            )

    if entities:
        async_add_entities(entities)


class TuyaLanWizardDPSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True

    def __init__(
        self,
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
        self.suffix = suffix

        self._attr_unique_id = f"{self.dev_id}-switch-{self.dp_id}"
        self._attr_name = (
            friendly_entity_name(profile, "switch", self.dp_id)
            or self.dev_id[-6:] + f"_{suffix}_dp" + str(self.dp_id)
        )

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
