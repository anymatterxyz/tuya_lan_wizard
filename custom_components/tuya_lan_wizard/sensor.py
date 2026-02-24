from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONCENTRATION_MICROGRAMS_PER_CUBIC_METER, PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .services.profile_service import (
    breezer_dp,
    friendly_entity_name,
    known_dps,
    resolve_profile,
)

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

    dps = known_dps(effective_data)
    has_known_dps = bool(dps)

    entities: list[SensorEntity] = []
    pm25_dp = breezer_dp("pm25")
    filter_life_dp = breezer_dp("filter_life")
    temp_outdoor_dp = breezer_dp("temp_outdoor")

    if pm25_dp:
        entities.append(
            TuyaLanWizardNumericSensor(
                coordinator=coordinator,
                entry=entry,
                data=data,
                dp_id=pm25_dp,
                suffix="pm25",
                unit=CONCENTRATION_MICROGRAMS_PER_CUBIC_METER,
                device_class=SensorDeviceClass.PM25,
                state_class=SensorStateClass.MEASUREMENT,
                profile=profile,
            )
        )
    if filter_life_dp:
        entities.append(
            TuyaLanWizardNumericSensor(
                coordinator=coordinator,
                entry=entry,
                data=data,
                dp_id=filter_life_dp,
                suffix="filter_life",
                unit=PERCENTAGE,
                device_class=None,
                state_class=SensorStateClass.MEASUREMENT,
                profile=profile,
            )
        )
    if temp_outdoor_dp:
        entities.append(
            TuyaLanWizardNumericSensor(
                coordinator=coordinator,
                entry=entry,
                data=data,
                dp_id=temp_outdoor_dp,
                suffix="temp_outdoor",
                unit=UnitOfTemperature.CELSIUS,
                device_class=SensorDeviceClass.TEMPERATURE,
                state_class=SensorStateClass.MEASUREMENT,
                profile=profile,
            )
        )

    if entities:
        async_add_entities(entities)


class TuyaLanWizardNumericSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(
        self,
        *,
        coordinator,
        entry: ConfigEntry,
        data: dict[str, Any],
        dp_id: int,
        suffix: str,
        unit: str | None,
        device_class: SensorDeviceClass | None,
        state_class: SensorStateClass | None,
        profile: str,
    ) -> None:
        super().__init__(coordinator)
        self.entry = entry
        self.data = data
        self.dev_id = data.get("device_id") or ""
        self.dp_id = int(dp_id)
        self.suffix = suffix
        self._attr_unique_id = f"{self.dev_id}-sensor-{self.dp_id}"
        self._attr_name = (
            friendly_entity_name(profile, "sensor", self.dp_id)
            or self.dev_id[-6:] + f"_{suffix}_dp" + str(self.dp_id)
        )
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_state_class = state_class

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    @property
    def native_value(self) -> int | float | None:
        dps = (self.coordinator.data or {}).get("dps")
        if not isinstance(dps, dict):
            return None
        raw = dps.get(str(self.dp_id))
        if raw is None:
            return None
        if isinstance(raw, (int, float)):
            return raw
        text = str(raw).strip()
        if not text:
            return None
        try:
            if "." in text:
                return float(text)
            return int(text)
        except ValueError:
            return None
