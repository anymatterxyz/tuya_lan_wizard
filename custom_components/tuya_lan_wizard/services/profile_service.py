from __future__ import annotations

from typing import Any

PROFILE_GENERIC = "generic"
PROFILE_RELAY_3DP = "relay_3dp"
PROFILE_BREEZER = "breezer"

_BREEZER_CATEGORIES = {
    "xfj",     # ventilation system (your device category from Tuya Cloud)
    "fs",      # fan
    "air",     # some OEM air devices
    "kj",      # air purifier / ventilation variants
    "breezer", # explicit custom category names
}

PROFILE_DEFS: dict[str, dict[str, list[int]]] = {
    PROFILE_GENERIC: {
        "switch_dps": [1],
        "select_dps": [],
    },
    PROFILE_RELAY_3DP: {
        "switch_dps": [1, 16],
        "select_dps": [14],
    },
    PROFILE_BREEZER: {
        "switch_dps": [1],
        "select_dps": [],
    },
}

BREEZER_CODE_TO_DP: dict[str, int] = {
    "switch": 1,
    "pm25": 2,
    "anion": 3,
    "filter_life": 4,
    "filter_reset": 5,
    "countdown_set": 6,
    "temp_outdoor": 7,
    "heat": 8,
}

FAN_CODE_HINTS = {
    "fan_speed",
    "fan_speed_enum",
    "fan_speed_percent",
    "speed",
    "work_mode",
}
LIGHT_CODE_HINTS = {
    "switch_led",
    "light",
    "bright_value",
    "temp_value",
    "colour_data",
    "scene_data",
}
HEAT_CODE_HINTS = {"heat", "temp_set", "temp_current", "temp_outdoor"}
AUX_AIR_CODE_HINTS = {"anion", "pm25", "filter_life", "filter_reset", "countdown_set"}


def known_dps(data: dict[str, Any]) -> set[int]:
    raw = data.get("dps")
    if not isinstance(raw, list):
        return set()
    result: set[int] = set()
    for item in raw:
        text = str(item).strip()
        if text.isdigit():
            result.add(int(text))
    return result


def resolve_profile(data: dict[str, Any]) -> str:
    explicit = str(data.get("profile") or "").strip()
    if explicit in PROFILE_DEFS:
        return explicit

    category = str(data.get("category") or "").strip().lower()
    if category in _BREEZER_CATEGORIES:
        return PROFILE_BREEZER

    codes = _cloud_codes(data)
    if {"anion", "heat", "countdown_set"}.issubset(codes):
        return PROFILE_BREEZER

    dps = known_dps(data)
    if 14 in dps or 16 in dps:
        return PROFILE_RELAY_3DP

    return PROFILE_GENERIC


def profile_switch_dps(data: dict[str, Any]) -> list[int]:
    profile = resolve_profile(data)
    return PROFILE_DEFS.get(profile, PROFILE_DEFS[PROFILE_GENERIC])["switch_dps"]


def profile_select_dps(data: dict[str, Any]) -> list[int]:
    profile = resolve_profile(data)
    return PROFILE_DEFS.get(profile, PROFILE_DEFS[PROFILE_GENERIC])["select_dps"]


def breezer_dp(code: str) -> int | None:
    return BREEZER_CODE_TO_DP.get(code)


def _cloud_codes(data: dict[str, Any]) -> set[str]:
    raw = data.get("cloud_codes")
    if not isinstance(raw, list):
        return set()
    out: set[str] = set()
    for code in raw:
        value = str(code).strip().lower()
        if value:
            out.add(value)
    return out


def detect_capabilities(data: dict[str, Any]) -> dict[str, bool]:
    codes = _cloud_codes(data)
    return {
        "has_cloud_codes": bool(codes),
        "has_fan": any(code in FAN_CODE_HINTS for code in codes),
        "has_light": any(code in LIGHT_CODE_HINTS for code in codes),
        "has_heat": any(code in HEAT_CODE_HINTS for code in codes),
        "has_air_quality": any(code in AUX_AIR_CODE_HINTS for code in codes),
    }


def friendly_entity_name(profile: str, platform: str, dp_id: int) -> str | None:
    if profile == PROFILE_BREEZER:
        names = {
            ("switch", 1): "Power",
            ("switch", 3): "Anion",
            ("switch", 8): "Heater",
            ("select", 6): "Countdown",
            ("sensor", 2): "PM2.5",
            ("sensor", 4): "Filter Life",
            ("sensor", 7): "Outdoor Temperature",
            ("button", 5): "Filter Reset",
        }
        return names.get((platform, dp_id))

    if profile == PROFILE_RELAY_3DP:
        names = {
            ("switch", 1): "Main Switch",
            ("switch", 16): "Backlight",
            ("select", 14): "Power-on State",
        }
        return names.get((platform, dp_id))

    if profile == PROFILE_GENERIC:
        if platform == "switch" and dp_id == 1:
            return "Switch"
    return None
