# services/probe_service.py
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..tuya.probe import probe_device as _probe_sync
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
