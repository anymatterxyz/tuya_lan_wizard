from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from homeassistant.core import HomeAssistant


@dataclass(frozen=True, slots=True)
class CloudDevice:
    device_id: str
    name: str | None
    local_key: str | None
    host: str | None
    mac: str | None
    product_key: str | None
    category: str | None
    status_codes: list[str]


@dataclass(frozen=True, slots=True)
class CloudListResult:
    devices: list[CloudDevice]


class CloudServiceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _normalize_devices(payload) -> list[CloudDevice]:
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict) and isinstance(payload.get("result"), list):
        items = payload["result"]
    else:
        raise CloudServiceError("cloud_unreachable", "Unexpected cloud response")

    devices: list[CloudDevice] = []
    for item in items:
        if not isinstance(item, dict):
            continue

        device_id = str(
            item.get("id")
            or item.get("device_id")
            or item.get("dev_id")
            or ""
        ).strip()
        if not device_id:
            continue

        name = item.get("name") or item.get("custom_name")
        local_key = item.get("local_key")
        host = item.get("ip") or item.get("ip_address")
        mac = item.get("mac")
        product_key = item.get("product_key") or item.get("productKey")
        category = item.get("category")
        status_codes: list[str] = []
        raw_status = item.get("status")
        if isinstance(raw_status, list):
            for point in raw_status:
                if not isinstance(point, dict):
                    continue
                code = str(point.get("code") or "").strip()
                if code:
                    status_codes.append(code)
        status_codes = sorted(set(status_codes))

        devices.append(
            CloudDevice(
                device_id=device_id,
                name=str(name).strip() if name is not None else None,
                local_key=str(local_key).strip() if local_key is not None else None,
                host=str(host).strip() if host is not None else None,
                mac=str(mac).strip() if mac is not None else None,
                product_key=str(product_key).strip() if product_key is not None else None,
                category=str(category).strip() if category is not None else None,
                status_codes=status_codes,
            )
        )

    devices.sort(key=lambda d: ((d.name or "").lower(), d.device_id))
    return devices


def _extract_local_key(payload) -> str | None:
    if not isinstance(payload, dict):
        return None

    for key in ("local_key", "localKey"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    for nested in ("result", "data"):
        value = payload.get(nested)
        if isinstance(value, dict):
            found = _extract_local_key(value)
            if found:
                return found
    return None


def _try_fetch_device_local_key(cloud, device_id: str) -> str | None:
    endpoints = [
        f"/v1.0/devices/{device_id}",
        f"/v1.0/iot-03/devices/{device_id}",
        f"/v1.0/iot-03/devices/{device_id}/specification",
    ]
    for endpoint in endpoints:
        try:
            payload = cloud.cloudrequest(endpoint, action="GET")
        except Exception:
            continue
        found = _extract_local_key(payload)
        if found:
            return found
    return None


def _enrich_missing_local_keys(cloud, devices: list[CloudDevice]) -> list[CloudDevice]:
    enriched: list[CloudDevice] = []
    for device in devices:
        if device.local_key:
            enriched.append(device)
            continue
        fetched = _try_fetch_device_local_key(cloud, device.device_id)
        if not fetched:
            enriched.append(device)
            continue
        enriched.append(
            CloudDevice(
                device_id=device.device_id,
                name=device.name,
                local_key=fetched,
                host=device.host,
                mac=device.mac,
                product_key=device.product_key,
                category=device.category,
                status_codes=list(device.status_codes),
            )
        )
    return enriched


def _list_cloud_devices_sync(
    access_id: str,
    access_secret: str,
    region: str,
    enrich_local_keys: bool,
) -> CloudListResult:
    try:
        import tinytuya  # type: ignore
    except Exception as e:
        raise CloudServiceError("cloud_unreachable", "tinytuya not available") from e

    try:
        cloud = tinytuya.Cloud(
            apiRegion=region,
            apiKey=access_id,
            apiSecret=access_secret,
        )
        raw = cloud.getdevices()
    except Exception as e:
        msg = str(e).lower()
        if any(token in msg for token in ("auth", "invalid", "permission", "sign")):
            raise CloudServiceError("invalid_auth", str(e)) from e
        raise CloudServiceError("cloud_unreachable", str(e)) from e

    if isinstance(raw, dict):
        success = raw.get("success")
        if success is False:
            code = str(raw.get("code") or "").lower()
            message = str(raw.get("msg") or raw.get("message") or "Cloud API error")
            if any(token in code for token in ("auth", "sign", "permission", "token")):
                raise CloudServiceError("invalid_auth", message)
            raise CloudServiceError("cloud_unreachable", message)

    devices = _normalize_devices(raw)
    if enrich_local_keys:
        devices = _enrich_missing_local_keys(cloud, devices)
    return CloudListResult(devices=devices)


async def list_cloud_devices(
    hass: HomeAssistant,
    *,
    access_id: str,
    access_secret: str,
    region: str,
    enrich_local_keys: bool = True,
) -> CloudListResult:
    return await hass.async_add_executor_job(
        _list_cloud_devices_sync,
        access_id,
        access_secret,
        region,
        enrich_local_keys,
    )


def _cloud_debug_device_sync(
    access_id: str,
    access_secret: str,
    region: str,
    device_id: str,
) -> dict[str, Any]:
    try:
        import tinytuya  # type: ignore
    except Exception as e:
        raise CloudServiceError("cloud_unreachable", "tinytuya not available") from e

    try:
        cloud = tinytuya.Cloud(
            apiRegion=region,
            apiKey=access_id,
            apiSecret=access_secret,
        )
    except Exception as e:
        msg = str(e).lower()
        if any(token in msg for token in ("auth", "invalid", "permission", "sign")):
            raise CloudServiceError("invalid_auth", str(e)) from e
        raise CloudServiceError("cloud_unreachable", str(e)) from e

    endpoints = [
        f"/v1.0/devices/{device_id}",
        f"/v1.0/devices/{device_id}/functions",
        f"/v1.0/devices/{device_id}/status",
        f"/v1.0/iot-03/devices/{device_id}",
        f"/v1.0/iot-03/devices/{device_id}/specification",
    ]

    payloads: dict[str, Any] = {}
    for endpoint in endpoints:
        try:
            payloads[endpoint] = cloud.cloudrequest(endpoint, action="GET")
        except Exception as err:
            payloads[endpoint] = {"request_error": str(err)}

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "region": region,
        "device_id": device_id,
        "endpoints": payloads,
    }


async def debug_cloud_device(
    hass: HomeAssistant,
    *,
    access_id: str,
    access_secret: str,
    region: str,
    device_id: str,
) -> dict[str, Any]:
    return await hass.async_add_executor_job(
        _cloud_debug_device_sync,
        access_id,
        access_secret,
        region,
        device_id,
    )
