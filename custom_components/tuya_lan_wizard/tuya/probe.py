from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ProbeAttempt:
    requested_version: str  # "none" | "3.3" | "3.4" | "3.5"
    ok: bool
    err_code: str | None          # tinytuya dict["Err"] like "904"/"914"
    err_name: str | None          # tinytuya dict["Error"] text
    exception_type: str | None    # e.g. "TimeoutError"
    exception_msg: str | None     # e.g. "timed out"
    status_sample: str            # short sample for UI/debug


@dataclass(frozen=True, slots=True)
class ProbeResult:
    ok: bool
    detected_version: str | None          # what we believe works
    status: dict[str, Any] | None
    attempts: list[ProbeAttempt]
    last_error: str | None                # compact label
    last_error_detail: str | None         # human readable detail


def _status_sample(payload: Any) -> str:
    if isinstance(payload, dict):
        if "dps" in payload and isinstance(payload["dps"], dict):
            # show only first few keys to keep UI readable
            keys = list(payload["dps"].keys())[:6]
            return f"dps keys: {keys}"
        if "Error" in payload or "Err" in payload:
            return f"Err={payload.get('Err')} {payload.get('Error')}"
        return "dict"
    if payload is None:
        return "-"
    return type(payload).__name__


def _call_status(dev) -> Any:
    # Some classes have timeout setter; keep it best-effort and quiet.
    for fn in ("set_socketTimeout", "set_timeout", "setSocketTimeout"):
        if hasattr(dev, fn):
            try:
                getattr(dev, fn)(3)
            except Exception:
                pass
            break
    return dev.status()


def _attempt(device_id: str, host: str, local_key: str, port: int, version: str | None) -> tuple[bool, Any, ProbeAttempt]:
    import tinytuya  # type: ignore

    requested = "none" if version is None else version
    try:
        dev = tinytuya.Device(device_id, host, local_key)
        try:
            dev.port = port
        except Exception:
            pass

        if version is not None:
            try:
                dev.set_version(float(version))
            except Exception:
                # if tinytuya doesn't like it, we still try status()
                pass

        payload = _call_status(dev)

        if isinstance(payload, dict) and "dps" in payload:
            att = ProbeAttempt(
                requested_version=requested,
                ok=True,
                err_code=None,
                err_name=None,
                exception_type=None,
                exception_msg=None,
                status_sample=_status_sample(payload),
            )
            return True, payload, att

        # tinytuya often returns dict with Err/Error
        err_code = payload.get("Err") if isinstance(payload, dict) else None
        err_name = payload.get("Error") if isinstance(payload, dict) else None

        att = ProbeAttempt(
            requested_version=requested,
            ok=False,
            err_code=str(err_code) if err_code is not None else None,
            err_name=str(err_name) if err_name is not None else None,
            exception_type=None,
            exception_msg=None,
            status_sample=_status_sample(payload),
        )
        return False, payload, att

    except Exception as e:
        att = ProbeAttempt(
            requested_version=requested,
            ok=False,
            err_code=None,
            err_name=None,
            exception_type=type(e).__name__,
            exception_msg=str(e),
            status_sample="-",
        )
        return False, None, att


def probe_device(device_id: str, host: str, local_key: str, port: int, protocol_version: str) -> ProbeResult:
    attempts: list[ProbeAttempt] = []

    # auto = только явные версии, без tinytuya "none"
    versions: list[str]
    if protocol_version == "auto":
        versions = ["3.3", "3.4", "3.5"]
    else:
        versions = [protocol_version]

    last_payload: Any = None

    for v in versions:
        ok, payload, att = _attempt(device_id, host, local_key, port, v)
        attempts.append(att)
        last_payload = payload
        if ok:
            return ProbeResult(
                ok=True,
                detected_version=v,
                status=payload if isinstance(payload, dict) else None,
                attempts=attempts,
                last_error=None,
                last_error_detail=None,
            )

    last = attempts[-1] if attempts else None
    if last is None:
        return ProbeResult(ok=False, detected_version=None, status=None, attempts=[], last_error="TuyaUnknown", last_error_detail="No attempts")

    if last.exception_type:
        return ProbeResult(
            ok=False,
            detected_version=None,
            status=last_payload if isinstance(last_payload, dict) else None,
            attempts=attempts,
            last_error=last.exception_type,
            last_error_detail=last.exception_msg or "-",
        )

    err = last.err_code or "-"
    name = last.err_name or "TuyaError"
    detail = name if err == "-" else f"{name} (Err={err})"
    return ProbeResult(
        ok=False,
        detected_version=None,
        status=last_payload if isinstance(last_payload, dict) else None,
        attempts=attempts,
        last_error=name,
        last_error_detail=detail,
    )