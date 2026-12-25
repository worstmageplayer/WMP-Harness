import asyncio
import ipaddress
import socket
from typing import Any, NamedTuple

import httpx
import psutil

MAX_REDIRECTS = 5
TOTAL_SECONDS = 30.0
NAT64 = ipaddress.ip_network("64:ff9b::/96")
BLOCKED = "Fetching local/internal network addresses is blocked."
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) LocalHarness/1.0"


class BlockedAddress(ValueError):
    pass


class Fetched(NamedTuple):
    url: str
    content_type: str
    charset: str
    data: bytes
    cut: bool

    @property
    def text(self) -> str:
        try:
            return self.data.decode(self.charset, errors="replace")
        except LookupError:
            return self.data.decode("utf-8", errors="replace")


def _inner_ipv4(ip: Any) -> Any:
    if ip.version == 4:
        return None
    if ip in NAT64:
        return ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
    return ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    inner = _inner_ipv4(ip)
    if inner is not None:
        return is_public(str(inner))
    return ip.is_global and not ip.is_multicast


def _own_addresses() -> set[str]:
    return {entry.address.split("%", 1)[0] for entries in psutil.net_if_addrs().values() for entry in entries}


async def _resolve(host: str, port: int) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(entry[4][0]) for entry in found))


async def public_addresses(host: str, port: int) -> list[str]:
    if not host or ("." not in host and ":" not in host):
        raise BlockedAddress(BLOCKED)
    addresses = await _resolve(host, port)
    own = _own_addresses()
    if not addresses or any(address in own or not is_public(address) for address in addresses):
        raise BlockedAddress(BLOCKED)
    return addresses


async def _read(resp: httpx.Response, url: httpx.URL, limit: int) -> Fetched:
    data = bytearray()
    async for chunk in resp.aiter_bytes():
        data += chunk
        if len(data) > limit:
            break
    return Fetched(
        url=str(url),
        content_type=resp.headers.get("content-type", "").lower(),
        charset=resp.charset_encoding or "utf-8",
        data=bytes(data[:limit]),
        cut=len(data) > limit,
    )


async def _follow(client: httpx.AsyncClient, url: httpx.URL, limit: int) -> Fetched:
    for _ in range(MAX_REDIRECTS + 1):
        if url.scheme not in ("http", "https"):
            raise ValueError("URL must start with http:// or https://")
        addresses = await public_addresses(url.host, url.port or (443 if url.scheme == "https" else 80))
        for idx, address in enumerate(addresses):
            request = client.build_request(
                "GET",
                url.copy_with(host=address),
                headers={"Host": url.netloc.decode("ascii"), "User-Agent": USER_AGENT},
                extensions={"sni_hostname": url.raw_host.decode("ascii")},
            )
            try:
                resp = await client.send(request, stream=True)
                break
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if idx == len(addresses) - 1:
                    raise
        try:
            if resp.has_redirect_location:
                url = url.join(resp.headers["location"])
                continue
            if resp.is_error:
                raise ValueError(f"{url.host} answered HTTP {resp.status_code}")
            return await _read(resp, url, limit)
        finally:
            await resp.aclose()
    raise ValueError("Too many redirects")


async def fetch(url: str, limit: int, transport: httpx.AsyncBaseTransport | None = None) -> Fetched:
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=False, transport=transport) as client:
        return await asyncio.wait_for(_follow(client, httpx.URL(url), limit), TOTAL_SECONDS)
