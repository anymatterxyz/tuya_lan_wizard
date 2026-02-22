from __future__ import annotations


class TuyaLanError(Exception):
    """Base error for Tuya LAN Wizard."""


class TuyaTimeout(TuyaLanError):
    """Timeout talking to device."""


class TuyaAuthFail(TuyaLanError):
    """Auth/decrypt failed (wrong local_key / protocol mismatch)."""


class TuyaRefused(TuyaLanError):
    """Connection refused / port closed."""


class TuyaUnsupported(TuyaLanError):
    """Unsupported protocol / operation."""


class TuyaUnknown(TuyaLanError):
    """Fallback unknown error."""
