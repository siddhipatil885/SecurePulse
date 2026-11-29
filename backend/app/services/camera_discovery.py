"""Authorized local-network ONVIF camera discovery."""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from urllib.parse import urlsplit
from uuid import uuid4
import xml.etree.ElementTree as ET

import httpx

from app.core.config import Settings
from app.core.exceptions import ApplicationError
from app.schemas.camera import DiscoveredCameraResponse, DiscoveredStreamProfile

logger = logging.getLogger(__name__)

_WS_DISCOVERY_MULTICAST = ("239.255.255.250", 3702)
_PROBE_TEMPLATE = """<?xml version="1.0" encoding="utf-8"?>
<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope"
            xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing"
            xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"
            xmlns:dn="http://www.onvif.org/ver10/network/wsdl">
  <e:Header>
    <w:MessageID>uuid:{message_id}</w:MessageID>
    <w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>
    <w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>
  </e:Header>
  <e:Body>
    <d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe>
  </e:Body>
</e:Envelope>"""


def parse_allowed_networks(allowed_cidrs: str) -> list[ipaddress.IPv4Network]:
    """Parse configured private discovery networks, rejecting malformed or unsafe CIDRs."""
    networks: list[ipaddress.IPv4Network] = []
    for item in allowed_cidrs.split(","):
        candidate = item.strip()
        if not candidate:
            continue
        network = ipaddress.ip_network(candidate, strict=False)
        if not isinstance(network, ipaddress.IPv4Network) or not network.is_private or network.is_link_local:
            continue
        networks.append(network)
    return networks


def validate_discovery_cidr(cidr_str: str, settings: Settings) -> ipaddress.IPv4Network:
    """Ensure requested network scan stays strictly inside authorized private subnets."""
    try:
        target = ipaddress.ip_network(cidr_str.strip(), strict=False)
    except ValueError:
        raise ApplicationError(
            "INVALID_NETWORK_CIDR",
            "Enter a valid IPv4 subnet (for example, 192.168.1.0/24).",
            422,
        ) from None
    if not isinstance(target, ipaddress.IPv4Network):
        raise ApplicationError("INVALID_NETWORK_CIDR", "Only IPv4 local networks are supported.", 422)
    if target.is_link_local or target.is_loopback or target.is_multicast or not target.is_private:
        raise ApplicationError(
            "DISCOVERY_FORBIDDEN",
            "Discovery is restricted to authorized private local networks.",
            403,
        )
    if target.prefixlen < 24:
        raise ApplicationError(
            "DISCOVERY_RANGE_TOO_LARGE",
            "Limit discovery scans to a /24 subnet (254 hosts) or smaller.",
            422,
        )
    allowed = parse_allowed_networks(settings.camera_discovery_allowed_cidrs)
    if not any(target.subnet_of(parent) for parent in allowed):
        raise ApplicationError(
            "DISCOVERY_FORBIDDEN",
            "This subnet is outside the configured CAMERA_DISCOVERY_ALLOWED_CIDRS allowlist.",
            403,
        )
    return target


def _parse_ws_discovery_matches(xml_bytes: bytes) -> list[str]:
    """Extract XAddrs URLs from a WS-Discovery ProbeMatch response."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return []
    urls: list[str] = []
    for elem in root.iter():
        if elem.tag.endswith("XAddrs") and elem.text:
            for token in elem.text.split():
                if token.startswith(("http://", "https://")):
                    urls.append(token)
    return urls


def _probe_ws_discovery(timeout_seconds: float) -> list[str]:
    """Send a bounded UDP WS-Discovery probe for ONVIF NetworkVideoTransmitter devices."""
    payload = _PROBE_TEMPLATE.format(message_id=uuid4()).encode("utf-8")
    xaddrs: list[str] = []
    seen: set[str] = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
            sock.settimeout(min(timeout_seconds, 2.5))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            sock.sendto(payload, _WS_DISCOVERY_MULTICAST)
            while len(xaddrs) < 32:
                try:
                    data, _addr = sock.recvfrom(8192)
                except socket.timeout:
                    break
                for url in _parse_ws_discovery_matches(data):
                    if url not in seen:
                        seen.add(url)
                        xaddrs.append(url)
    except OSError as error:
        logger.debug("WS-Discovery socket closed early: %s", type(error).__name__)
    return xaddrs


def _extract_tag_text(xml_text: str, tag_suffix: str) -> str | None:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    for elem in root.iter():
        if elem.tag.endswith(tag_suffix) and elem.text and elem.text.strip():
            return elem.text.strip()
    return None


def _extract_profiles(xml_text: str) -> list[DiscoveredStreamProfile]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    profiles: list[DiscoveredStreamProfile] = []
    for elem in root.iter():
        if elem.tag.endswith("Profiles"):
            token = elem.attrib.get("token")
            if not token:
                continue
            name = token
            encoding = None
            width = None
            height = None
            for child in elem.iter():
                if child.tag.endswith("Name") and child.text and name == token:
                    name = child.text.strip()
                elif child.tag.endswith("Encoding") and child.text:
                    encoding = child.text.strip()
                elif child.tag.endswith("Width") and child.text and child.text.strip().isdigit():
                    width = child.text.strip()
                elif child.tag.endswith("Height") and child.text and child.text.strip().isdigit():
                    height = child.text.strip()
            resolution = f"{width}x{height}" if width and height else None
            profiles.append(
                DiscoveredStreamProfile(
                    token=token,
                    name=name,
                    encoding=encoding,
                    resolution=resolution,
                )
            )
    return profiles


async def _fetch_onvif_metadata(
    xaddr: str,
    timeout_seconds: float,
) -> tuple[str | None, str | None, list[DiscoveredStreamProfile]]:
    """Query unauthenticated/basic ONVIF DeviceInformation & Profiles if exposed."""
    device_body = (
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
        '<s:Body xmlns:tds="http://www.onvif.org/ver10/device/wsdl">'
        "<tds:GetDeviceInformation/></s:Body></s:Envelope>"
    )
    profiles_body = (
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
        '<s:Body xmlns:trt="http://www.onvif.org/ver10/media/wsdl">'
        "<trt:GetProfiles/></s:Body></s:Envelope>"
    )
    manufacturer = None
    model = None
    profiles: list[DiscoveredStreamProfile] = []
    headers = {"Content-Type": "application/soap+xml; charset=utf-8"}
    try:
        async with httpx.AsyncClient(timeout=min(timeout_seconds, 2.0), trust_env=False) as client:
            info_res = await client.post(xaddr, content=device_body, headers=headers)
            if info_res.status_code == 200:
                manufacturer = _extract_tag_text(info_res.text, "Manufacturer")
                model = _extract_tag_text(info_res.text, "Model")
            media_xaddr = re.sub(r"/onvif/device_service$", "/onvif/media_service", xaddr)
            prof_res = await client.post(media_xaddr, content=profiles_body, headers=headers)
            if prof_res.status_code == 200:
                profiles = _extract_profiles(prof_res.text)
    except httpx.HTTPError:
        pass
    return manufacturer, model, profiles


async def discover_onvif_cameras(
    network_cidr: str,
    settings: Settings,
    timeout_seconds: float = 2.0,
) -> list[DiscoveredCameraResponse]:
    """Discover ONVIF cameras within an authorized local IPv4 subnet."""
    target = validate_discovery_cidr(network_cidr, settings)
    xaddrs = _probe_ws_discovery(timeout_seconds)
    discovered: list[DiscoveredCameraResponse] = []
    seen_ips: set[str] = set()
    for xaddr in xaddrs:
        parsed = urlsplit(xaddr)
        host = parsed.hostname
        if not host:
            continue
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            continue
        if not isinstance(ip, ipaddress.IPv4Address) or ip not in target or host in seen_ips:
            continue
        seen_ips.add(host)
        manufacturer, model, profiles = await _fetch_onvif_metadata(xaddr, timeout_seconds)
        discovered.append(
            DiscoveredCameraResponse(
                ip_address=host,
                port=parsed.port or 80,
                manufacturer=manufacturer,
                model=model,
                protocol="onvif",
                onvif_xaddr=xaddr,
                profiles=profiles,
            )
        )
    return discovered
