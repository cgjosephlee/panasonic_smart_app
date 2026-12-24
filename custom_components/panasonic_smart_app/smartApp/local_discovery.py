"""SSDP discovery and GWID mapping helpers for Panasonic local modules."""

import asyncio
import contextlib
import ipaddress
import json
import logging
import re
import socket

from .const import (
    LOCAL_PORT,
    LOCAL_PORT_PROBE_TIMEOUT,
    LOCAL_SSDP_ADDRESS,
    LOCAL_SSDP_MARKERS,
    LOCAL_SSDP_PORT,
    LOCAL_SSDP_SEARCH_TARGETS,
    LOCAL_SSDP_TIMEOUT,
)
from .taiseia import LocalDeviceEndpoint

_LOGGER = logging.getLogger(__name__)
_MAC_RE = re.compile(r"^[0-9A-F]{12}$")


def normalize_mac_gwid(gwid: str) -> str:
    """Return an upper-case 12-hex MAC GWID, or empty string for non-MAC GWIDs."""
    mac = gwid.strip().upper().replace(":", "").replace("-", "")
    return mac if _MAC_RE.fullmatch(mac) else ""


def normalize_gwid_key(gwid: str) -> str:
    """Normalize MAC GWIDs to bare upper-case hex while preserving non-MAC GWIDs."""
    mac = normalize_mac_gwid(gwid)
    return mac if mac else gwid.strip()


def parse_local_devices(raw: str | dict[str, str] | None) -> dict[str, str]:
    """Parse and validate a manual GWID -> host override mapping."""
    if raw is None:
        return {}

    if isinstance(raw, str):
        if not raw.strip():
            return {}
        parsed = json.loads(raw)
    elif isinstance(raw, dict):
        parsed = raw
    else:
        raise ValueError("local_devices must be a JSON object string or dict")

    if not isinstance(parsed, dict):
        raise ValueError("local_devices must be a JSON object")

    result: dict[str, str] = {}
    for key, value in parsed.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("local_devices keys must be non-empty strings")
        if not isinstance(value, str) or not value.strip():
            raise ValueError("local_devices hosts must be non-empty strings")
        host = value.strip()
        if any(char.isspace() for char in host):
            raise ValueError(f"local_devices host must not contain whitespace: {host!r}")
        result[normalize_gwid_key(key)] = host

    return result


def format_local_devices(mapping: dict[str, str] | str | None) -> str:
    """Format a manual GWID -> host mapping as a JSON string for config forms."""
    if not mapping:
        return ""
    if isinstance(mapping, str):
        return mapping
    return json.dumps(mapping, ensure_ascii=False)


def match_device_for_endpoint(
    endpoint: LocalDeviceEndpoint,
    devices_by_gwid: dict[str, dict],
) -> tuple[str, dict] | None:
    """Match a discovered /device.xml endpoint to a cloud device entry."""
    if endpoint.mac and endpoint.mac in devices_by_gwid:
        return (endpoint.mac, devices_by_gwid[endpoint.mac])
    return None


def parse_gw_ip(raw: str | None) -> str | None:
    """Parse a plain or quoted IPv4 string from UserGetGWIP, rejecting 0.0.0.0."""
    if not raw:
        return None
    text = raw.strip().strip('"').strip()
    if not text:
        return None
    try:
        addr = ipaddress.IPv4Address(text)
    except ValueError:
        return None
    return None if addr.is_unspecified else str(addr)


async def is_local_port_open(
    host: str,
    port: int = LOCAL_PORT,
    timeout: float = LOCAL_PORT_PROBE_TIMEOUT,
) -> bool:
    """Return True if a single TCP connection to host:port succeeds."""
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port),
            timeout=timeout,
        )
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()
    return True


class _SSDPProtocol(asyncio.DatagramProtocol):
    """Collect IPv4 responder addresses matching Panasonic SSDP markers."""

    def __init__(self, hosts: set[str]) -> None:
        self._hosts = hosts

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        text = data.decode("utf-8", errors="ignore").lower()
        if any(marker in text for marker in LOCAL_SSDP_MARKERS):
            self._hosts.add(addr[0])


async def ssdp_search(timeout: float = LOCAL_SSDP_TIMEOUT) -> set[str]:
    """Send SSDP M-SEARCH probes for Panasonic modules and return responder IPs."""
    hosts: set[str] = set()
    loop = asyncio.get_running_loop()

    sock: socket.socket | None = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.bind(("0.0.0.0", 0))
        sock.setblocking(False)
        transport, _ = await loop.create_datagram_endpoint(
            lambda: _SSDPProtocol(hosts),
            sock=sock,
        )
        sock = None
    except OSError as exc:
        if sock is not None:
            sock.close()
        _LOGGER.debug("SSDP socket setup failed: %s", exc)
        return hosts

    try:
        for target in LOCAL_SSDP_SEARCH_TARGETS:
            message = (
                "M-SEARCH * HTTP/1.1\r\n"
                f"HOST: {LOCAL_SSDP_ADDRESS}:{LOCAL_SSDP_PORT}\r\n"
                'MAN: "ssdp:discover"\r\n'
                "MX: 2\r\n"
                f"ST: {target}\r\n\r\n"
            ).encode("utf-8")
            try:
                transport.sendto(message, (LOCAL_SSDP_ADDRESS, LOCAL_SSDP_PORT))
            except OSError as exc:
                _LOGGER.debug("SSDP send failed for %s: %s", target, exc)
        await asyncio.sleep(timeout)
    finally:
        transport.close()

    return hosts
