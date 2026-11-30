"""
Outbound URL guard for tenant-supplied destinations (webhooks, connector
base URLs, feeds). Prevents server-side request forgery into the platform's
own network: only public hosts are allowed, checked at registration and
again before every request (DNS answers can change).
"""

import asyncio
import ipaddress
import socket
from typing import Iterable, Optional
from urllib.parse import urlsplit


class UnsafeURL(ValueError):
    pass


def _is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


def check_url_shape(url: str, *, allow_http: bool = False, allowed_host_suffixes: Optional[Iterable[str]] = None) -> str:
    parts = urlsplit(url)
    if parts.scheme not in (("https", "http") if allow_http else ("https",)):
        raise UnsafeURL("URL must use https" + (" or http" if allow_http else ""))
    if parts.username or parts.password:
        raise UnsafeURL("URL must not contain credentials")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeURL("URL has no host")
    if host in ("localhost",) or host.endswith((".localhost", ".local", ".internal")):
        raise UnsafeURL("URL host is not public")
    try:
        literal_public = _is_public(host)
    except ValueError:
        literal_public = None  # a DNS name, resolved before each request
    if literal_public is False:
        raise UnsafeURL("URL host is not a public address")
    if allowed_host_suffixes:
        suffixes = [s.lower().lstrip(".") for s in allowed_host_suffixes]
        if not any(host == s or host.endswith("." + s) for s in suffixes):
            raise UnsafeURL(f"URL host must be one of: {', '.join(suffixes)}")
    return host


async def resolve_public(host: str, port: int = 443) -> None:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise UnsafeURL("URL host does not resolve") from e
    addresses = {info[4][0] for info in infos}
    if not addresses or not all(_is_public(a) for a in addresses):
        raise UnsafeURL("URL host resolves to a non-public address")


async def assert_public_url(url: str, *, allow_http: bool = False, allowed_host_suffixes=None) -> None:
    host = check_url_shape(url, allow_http=allow_http, allowed_host_suffixes=allowed_host_suffixes)
    port = urlsplit(url).port or (443 if url.startswith("https") else 80)
    await resolve_public(host, port)
