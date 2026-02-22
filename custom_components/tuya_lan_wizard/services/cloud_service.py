from __future__ import annotations

from dataclasses import dataclass

from homeassistant.core import HomeAssistant


@dataclass(frozen=True, slots=True)
class CloudDevice:
    device_id: str
    name: str | None
    local_key: str | None
    host: str | None
    product_key: str | None
    category: str | None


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
        product_key = item.get("product_key") or item.get("productKey")
        category = item.get("category")

        devices.append(
            CloudDevice(
                device_id=device_id,
                name=str(name).strip() if name is not None else None,
                local_key=str(local_key).strip() if local_key is not None else None,
                host=str(host).strip() if host is not None else None,
                product_key=str(product_key).strip() if product_key is not None else None,
                category=str(category).strip() if category is not None else None,
            )
        )

    devices.sort(key=lambda d: ((d.name or "").lower(), d.device_id))
    return devices


def _list_cloud_devices_sync(access_id: str, access_secret: str, region: str) -> CloudListResult:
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
    return CloudListResult(devices=devices)


async def list_cloud_devices(
    hass: HomeAssistant,
    *,
    access_id: str,
    access_secret: str,
    region: str,
) -> CloudListResult:
    return await hass.async_add_executor_job(
        _list_cloud_devices_sync,
        access_id,
        access_secret,
        region,
    )
