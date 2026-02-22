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
