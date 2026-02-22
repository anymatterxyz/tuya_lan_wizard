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