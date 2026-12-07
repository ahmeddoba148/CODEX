"""Network validation shared by the API and the media subprocess."""
import ipaddress
import re
import socket
from urllib.parse import urlsplit

LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z", re.ASCII)
LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain", ".home.arpa", ".test", ".invalid", ".onion", ".example")
TRANSITION = tuple(ipaddress.ip_network(cidr) for cidr in ("64:ff9b::/96", "64:ff9b:1::/48", "2001::/32", "2002::/16"))

def public_ip(value):
    ip = ipaddress.ip_address(value)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return public_ip(str(ip.ipv4_mapped))
        if any(ip in net for net in TRANSITION):
            return False
    return ip.is_global and not any((ip.is_multicast, ip.is_reserved, ip.is_loopback, ip.is_link_local))

def public_url(value):
    if not isinstance(value, str) or len(value) > 8192 or not value or any(ord(c) <= 32 or ord(c) == 127 for c in value) or "\\" in value:
        raise ValueError("BLOCKED_ADDRESS")
    url = urlsplit(value)
    host = (url.hostname or "").rstrip(".")
    if url.scheme not in ("http", "https") or url.username is not None or url.password is not None or "%" in host or not host:
        raise ValueError("BLOCKED_ADDRESS")
    if url.port not in (None, 443 if url.scheme == "https" else 80):
        raise ValueError("BLOCKED_ADDRESS")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        host = host.encode("idna").decode("ascii").lower().rstrip(".")
        if (len(host) > 253 or "." not in host or not all(LABEL.fullmatch(part) for part in host.split("."))
                or not any(ch.isalpha() for ch in host.rsplit(".",1)[-1]) or host.endswith(LOCAL_SUFFIXES)
                or re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", host)):
            raise ValueError("BLOCKED_ADDRESS")
    else:
        if not public_ip(host):
            raise ValueError("BLOCKED_ADDRESS")
    return url.geturl()

def public_address(address):
    if not isinstance(address, tuple):
        raise OSError("Non-public network destination blocked")
    host = address[0].split("%")[0]
    try:
        ipaddress.ip_address(host)
    except ValueError:
        records = socket.getaddrinfo(host, address[1], type=socket.SOCK_STREAM)
        if not records or any(not public_ip(item[4][0]) for item in records):
            raise OSError("Non-public network destination blocked")
        # Pin the address checked above; never resolve the name again to connect.
        return records[0][4]
    if not public_ip(host):
        raise OSError("Non-public network destination blocked")
    return address
