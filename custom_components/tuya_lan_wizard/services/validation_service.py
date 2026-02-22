from __future__ import annotations

import ipaddress
from dataclasses import replace

from ..models.draft_device import DraftDevice


class ValidationError(Exception):
    """Raised when user input is invalid."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


def validate_draft(draft: DraftDevice) -> DraftDevice:
    """Validate and normalize a draft device. No network calls here."""
    host = draft.host.strip()

    if not host:
        raise ValidationError("host", "empty")

    # Allow "ip" or "ip:port"
    if ":" in host and host.count(":") == 1:
        ip_part, port_part = host.split(":")
        ip_part = ip_part.strip()
        port_part = port_part.strip()
        if not port_part.isdigit():
            raise ValidationError("host", "bad_port")
        port = int(port_part)
        host = ip_part
    else:
        port = draft.port

    try:
        ip = ipaddress.ip_address(host)
        # LAN-first: block non-private IPs by default
        if not ip.is_private:
            raise ValidationError("host", "not_private_ip")
    except ValueError as e:
        raise ValidationError("host", "bad_ip") from e

    if ip.version != 4:
        raise ValidationError("host", "ipv6_not_supported")

    if not (1 <= port <= 65535):
        raise ValidationError("port", "range")

    device_id = draft.device_id.strip()
    if len(device_id) < 6:
        raise ValidationError("device_id", "too_short")

    local_key = draft.local_key.strip()
    if len(local_key) < 8:
        raise ValidationError("local_key", "too_short")

    protocol = (draft.protocol_version or "auto").strip()
    if protocol not in {"auto", "3.3", "3.4", "3.5"}:
        raise ValidationError("protocol_version", "unsupported")

    name = draft.name.strip() if draft.name else None
    if name == "":
        name = None

    return DraftDevice(
        host=str(ip),
        device_id=device_id,
        local_key=local_key,
        port=port,
        protocol_version=protocol,
        name=name,
    )
