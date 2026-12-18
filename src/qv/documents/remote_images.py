"""Opt-in Markdown artwork. Only raster data URIs reach the offline page."""

import base64
import http.client
import ipaddress
import socket
import ssl
import time
from urllib.parse import quote, urlsplit


def fetch(source, limit, timeout):
    try:
        url = urlsplit(source)
        if (
            url.scheme != "https"
            or url.port not in (443, None)
            or url.username is not None
            or not url.hostname
            or "%" in url.hostname
            or "\\" in url.netloc
        ):
            return None
        host = url.hostname.encode("idna").decode("ascii")
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        # Connect to a checked address directly. TLS still authenticates the named host.
        for family, _, _, _, address in sorted(
            addresses, key=lambda row: row[0] != socket.AF_INET
        ):
            ip = ipaddress.ip_address(address[0])
            if not ip.is_global or ip.is_multicast or getattr(ip, "ipv4_mapped", None):
                continue
            break
        else:
            return None
        target = quote(url.path or "/", safe="/%:@!$&'()*+,;=-._~")
        if url.query:
            target += "?" + quote(url.query, safe="=&%/?+:;,")
        context = ssl.create_default_context()
        with (
            socket.create_connection((address[0], 443), timeout=timeout) as raw,
            context.wrap_socket(raw, server_hostname=host) as secured,
        ):
            connection = http.client.HTTPSConnection(host, context=context)
            connection.sock = secured
            connection.request(
                "GET",
                target,
                headers={
                    "Accept": "image/png,image/jpeg,image/gif,image/webp",
                    "Connection": "close",
                },
            )
            with connection.getresponse() as reply:
                mime = reply.headers.get_content_type()
                if reply.status != 200 or mime not in (
                    "image/png",
                    "image/jpeg",
                    "image/webp",
                    "image/gif",
                ):
                    return None
                if reply.length and reply.length > limit:
                    return None
                data = bytearray()
                end = time.monotonic() + timeout
                while len(data) <= limit and time.monotonic() < end:
                    chunk = reply.read1(min(65536, limit + 1 - len(data)))
                    if not chunk:
                        if data:
                            return f"data:{mime};base64," + base64.b64encode(
                                data
                            ).decode("ascii")
                        break
                    data.extend(chunk)
    except (OSError, ValueError, http.client.HTTPException):
        return None


def load(sources, cancelled):
    images = {}
    end = time.monotonic() + 15
    remaining = 24 << 20
    for source in sources[:16]:
        timeout = min(4, end - time.monotonic())
        if cancelled.is_set() or timeout <= 0 or remaining <= 0:
            break
        data = fetch(source, min(8 << 20, remaining), timeout)
        if data:
            remaining -= len(data) * 3 // 4
            images[source] = data
    return images
