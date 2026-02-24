from __future__ import annotations

import ipaddress
import subprocess
import socket
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Iterable

from homeassistant.core import HomeAssistant

from ..tuya.probe import probe_device as _probe_sync


def _discover_local_ipv4() -> set[str]:
    ips: set[str] = set()

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            ips.add(ip)
    except Exception:
        pass

    try:
        _, _, resolved = socket.gethostbyname_ex(socket.gethostname())
        for ip in resolved:
            ips.add(ip)
    except Exception:
        pass

    clean: set[str] = set()
    for ip in ips:
        try:
            parsed = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if parsed.version == 4 and parsed.is_private:
            clean.add(str(parsed))
    return clean


def _parse_subnets(text: str | None) -> list[ipaddress.IPv4Network]:
    if not text:
        return []

    networks: list[ipaddress.IPv4Network] = []
    for raw in text.split(","):
        token = raw.strip()
        if not token:
            continue
        try:
            if "/" in token:
                net = ipaddress.ip_network(token, strict=False)
            else:
                # Single IP -> assume /24 network
                ip = ipaddress.ip_address(token)
                if ip.version != 4:
                    continue
                net = ipaddress.ip_network(f"{ip}/24", strict=False)
        except ValueError:
            continue
        if isinstance(net, ipaddress.IPv4Network):
            networks.append(net)
    return networks


def _candidate_hosts(subnets: str | None = None) -> list[str]:
    parsed = _parse_subnets(subnets)
    if parsed:
        networks = parsed
    else:
        networks = [
            ipaddress.ip_network(f"{ip}/24", strict=False) for ip in _discover_local_ipv4()
        ]

    hosts: set[str] = set()
    for net in networks:
        for host in net.hosts():
            hosts.add(str(host))
    return sorted(hosts)


def _parse_arp_output(text: str) -> list[str]:
    ips: list[str] = []
    for token in text.replace("(", " ").replace(")", " ").split():
        try:
            ip = ipaddress.ip_address(token)
        except ValueError:
            continue
        if ip.version == 4 and ip.is_private:
            ips.append(str(ip))
    return ips


def _normalize_mac(value: str | None) -> str | None:
    if not value:
        return None
    hexchars = re.sub(r"[^0-9A-Fa-f]", "", value)
    if len(hexchars) != 12:
        return None
    return hexchars.lower()


def _arp_mac_map() -> dict[str, str]:
    commands = [
        ["ip", "neigh"],
        ["arp", "-a"],
    ]
    ip_regex = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})")
    mac_regex = re.compile(r"([0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5})")
    result: dict[str, str] = {}

    for cmd in commands:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
        except Exception:
            continue

        lines = ((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()
        for line in lines:
            ip_match = ip_regex.search(line)
            mac_match = mac_regex.search(line)
            if not ip_match or not mac_match:
                continue
            ip = ip_match.group(1)
            mac = _normalize_mac(mac_match.group(1))
            if not mac:
                continue
            try:
                parsed = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if parsed.version == 4 and parsed.is_private:
                result[str(parsed)] = mac

        if result:
            return result
    return result


def resolve_host_by_mac(*, device_mac: str, subnets: str | None = None) -> str | None:
    """Resolve private IPv4 host by MAC using ARP table."""
    wanted = _normalize_mac(device_mac)
    if not wanted:
        return None

    allowed_nets = _parse_subnets(subnets)
    mac_map = _arp_mac_map()
    for ip, mac in mac_map.items():
        if mac != wanted:
            continue
        if not allowed_nets:
            return ip
        parsed_ip = ipaddress.ip_address(ip)
        if any(parsed_ip in net for net in allowed_nets):
            return ip
    return None


def _arp_hosts() -> list[str]:
    commands = [
        ["ip", "neigh"],
        ["arp", "-a"],
    ]
    for cmd in commands:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
        except Exception:
            continue
        data = (proc.stdout or "") + "\n" + (proc.stderr or "")
        found = _parse_arp_output(data)
        if found:
            # Keep order and deduplicate
            seen: set[str] = set()
            ordered: list[str] = []
            for ip in found:
                if ip not in seen:
                    seen.add(ip)
                    ordered.append(ip)
            return ordered
    return []


def _prioritized_candidates(subnets: str | None = None) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    # ARP first: recently active hosts are high-signal candidates.
    for ip in _arp_hosts():
        if ip not in seen:
            seen.add(ip)
            ordered.append(ip)
    for ip in _candidate_hosts(subnets=subnets):
        if ip not in seen:
            seen.add(ip)
            ordered.append(ip)
    return ordered


def _is_port_open(host: str, port: int, timeout_sec: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout_sec):
            return True
    except Exception:
        return False


def _scan_open_hosts(
    *,
    port: int = 6668,
    timeout_sec: float = 0.20,
    subnets: str | None = None,
) -> list[str]:
    candidates = _prioritized_candidates(subnets=subnets)
    if not candidates:
        return []

    open_map: dict[str, bool] = {}
    workers = min(96, max(16, len(candidates) // 4))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(_is_port_open, host, port, timeout_sec): host for host in candidates
        }
        for future in as_completed(future_map):
            host = future_map[future]
            try:
                open_map[host] = bool(future.result())
            except Exception:
                continue
    # Keep original priority order.
    return [host for host in candidates if open_map.get(host)]


def _probe_one(host: str, device_id: str, local_key: str, port: int) -> bool:
    result = _probe_sync(
        device_id=device_id,
        host=host,
        local_key=local_key,
        port=port,
        protocol_version="auto",
    )
    return bool(result.ok)


def _probe_hosts_parallel(
    hosts: Iterable[str],
    *,
    device_id: str,
    local_key: str,
    port: int,
    max_workers: int = 24,
) -> str | None:
    host_list = list(hosts)
    if not host_list:
        return None

    workers = min(max_workers, max(1, len(host_list)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(_probe_one, host, device_id, local_key, port): host
            for host in host_list
        }
        for future in as_completed(future_map):
            host = future_map[future]
            try:
                if future.result():
                    return host
            except Exception:
                continue
    return None


def _resolve_host_sync(
    device_id: str,
    local_key: str,
    port: int = 6668,
    subnets: str | None = None,
) -> str | None:
    # Two-pass port scan: fast then slightly slower for sleepy devices.
    open_hosts = _scan_open_hosts(port=port, timeout_sec=0.20, subnets=subnets)
    if not open_hosts:
        open_hosts = _scan_open_hosts(port=port, timeout_sec=0.45, subnets=subnets)
    if not open_hosts:
        return None

    # Small sequential head keeps best candidates deterministic and fast.
    head = open_hosts[:8]
    for host in head:
        if _probe_one(host, device_id, local_key, port):
            return host

    # Probe tail in parallel with bounded workers.
    return _probe_hosts_parallel(
        open_hosts[8:],
        device_id=device_id,
        local_key=local_key,
        port=port,
    )


async def resolve_host_for_device(
    hass: HomeAssistant,
    *,
    device_id: str,
    local_key: str,
    port: int = 6668,
    subnets: str | None = None,
) -> str | None:
    if not device_id or not local_key:
        return None
    return await hass.async_add_executor_job(
        _resolve_host_sync,
        device_id,
        local_key,
        port,
        subnets,
    )
