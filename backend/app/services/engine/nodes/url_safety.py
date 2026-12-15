import ipaddress
import socket
from urllib.parse import urlsplit

ALLOWED_SCHEMES = ("http", "https")

# NAT64 addresses wrap an IPv4 address inside IPv6 (64:ff9b::7f00:1 is 127.0.0.1),
# and Python's is_global does not catch them.
NAT64_NETWORK = ipaddress.ip_network("64:ff9b::/96")


def check_url_is_public(url: str) -> None:
    """Raise ValueError unless url is an http/https URL that only points to public IPs.

    The hostname is resolved and EVERY address it returns must be public. Private,
    loopback, link-local (cloud metadata), reserved, multicast and unspecified
    addresses are rejected.
    """
    parts = urlsplit(url)

    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValueError("URL scheme is not allowed, use http or https")

    host = parts.hostname
    if not host:
        raise ValueError("URL has no hostname")

    try:
        port = parts.port
    except ValueError:
        raise ValueError("URL has an invalid port") from None
    if port is None:
        port = 443 if parts.scheme.lower() == "https" else 80

    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise ValueError("URL hostname could not be resolved") from None

    if not addresses:
        raise ValueError("URL hostname could not be resolved")

    for address in addresses:
        # An IPv6 address can end with a zone like "%eth0"; ip_address() rejects that.
        ip = ipaddress.ip_address(str(address[4][0]).split("%")[0])
        # is_global is False for private, loopback, link-local, reserved, unspecified and
        # carrier-grade NAT ranges. Multicast needs its own check.
        if not ip.is_global or ip.is_multicast or (ip.version == 6 and ip in NAT64_NETWORK):
            raise ValueError("URL points to a private or internal address, which is not allowed")
