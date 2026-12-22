"""Outbound-URL safety for tools that fetch a URL a model asked for.

Model output can be steered by prompt-injected content, so a fetch tool must
not open whatever URL it is handed. This module is the one place that decides
whether a URL may be opened: http/https only, every resolved address public,
every redirect hop checked again, and the response body bounded.

Residual risk: the address is checked when the URL is validated and resolved
again when urllib connects, which leaves a DNS-rebinding window. Pinning the
connection to the validated address would close it, but a socket opened by
hand bypasses ``HTTP_PROXY``/``HTTPS_PROXY``, so that is deliberately not done.
See docs/security-hardening.md.
"""

from __future__ import annotations

import ipaddress
import socket
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http.client import HTTPMessage
from typing import IO

from .config import redact_secrets

DEFAULT_MAX_BYTES = 2_000_000
_MAX_REDIRECTS = 5

# Names that never need a DNS lookup to be refused.
_LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})
_LOCAL_SUFFIXES = (".local", ".internal")

# IPv6 ranges that carry an IPv4 destination. A network-specific NAT64 prefix looks like any
# other global address and cannot be recognized here; see docs/security-hardening.md.
_NAT64_WELL_KNOWN = ipaddress.IPv6Network("64:ff9b::/96")
_IPV4_COMPATIBLE = ipaddress.IPv6Network("::/96")  # deprecated by RFC 4291

# Redirects forward request headers to whichever host answers, so a credential
# header would follow a redirect to another origin.
_CREDENTIAL_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization"})


class UnsafeURLError(PermissionError):
    """The URL's destination is blocked by policy (private, loopback, unresolvable)."""


@dataclass(frozen=True)
class FetchedPage:
    status: int
    body: bytes
    final_url: str


def _blocked(url: str) -> UnsafeURLError:
    return UnsafeURLError(f"Private/loopback URL blocked by security policy: {redact_secrets(url)}")


def _is_public(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        # `is_global` calls the NAT64 and IPv4-compatible ranges global whatever IPv4 address
        # they carry, so judge the carried address (or refuse the deprecated range).
        if address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        elif address in _NAT64_WELL_KNOWN:
            address = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
        elif address in _IPV4_COMPATIBLE:
            return False
    # `is_global` alone accepts multicast ranges on some Python versions.
    return address.is_global and not address.is_multicast


def assert_public_http_url(url: str, *, allow_private: bool = False) -> None:
    """Raise unless ``url`` is an http(s) URL whose host resolves only to public addresses.

    ``ValueError`` means the URL is malformed, uses another scheme, or has an authority
    that urllib would read differently from ``urlparse`` (userinfo or percent-escapes).
    ``UnsafeURLError`` means the destination is blocked by policy.
    ``allow_private=True`` skips only the address checks; the scheme and shape rules always apply.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("url is required")
    if any(ch.isspace() or ch == "\\" or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        raise ValueError("URL must not contain whitespace, control characters or backslashes")

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(
            f"Unsupported URL scheme {parsed.scheme!r}; only http and https are allowed"
        )
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise ValueError("URL has no host")
    # urllib percent-decodes the host before dialing it and does not understand userinfo,
    # so a host containing either is judged as one name and opened as another:
    # http://%31%32%37.0.0.1.nip.io/ resolves as written but dials 127.0.0.1.nip.io.
    # A fetch URL's authority is a bare host[:port].
    if "%" in parsed.netloc or "@" in parsed.netloc:
        raise ValueError("URL host must not contain percent-escapes or credentials")
    try:
        port = parsed.port
    except ValueError as err:
        raise ValueError("URL has an invalid port") from err

    if allow_private:
        return
    if hostname in _LOCAL_HOSTNAMES or hostname.endswith(_LOCAL_SUFFIXES):
        raise _blocked(url)

    # Resolve here so a public-looking name cannot hide a private address, and a
    # numeric spelling (decimal, octal, hex) is judged by what it resolves to.
    try:
        infos = socket.getaddrinfo(
            hostname, port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM
        )
        addresses = {ipaddress.ip_address(info[4][0]) for info in infos}
    except (OSError, ValueError) as err:
        raise UnsafeURLError(f"Unable to safely resolve URL host: {hostname}") from err
    if not addresses or not all(_is_public(address) for address in addresses):
        raise _blocked(url)


class _ValidatingRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-run the URL policy on every redirect hop before urllib follows it."""

    max_redirections = _MAX_REDIRECTS

    def __init__(
        self, *, allow_private: bool, host_allowed: Callable[[str], bool] | None = None
    ) -> None:
        super().__init__()
        self._allow_private = allow_private
        self._host_allowed = host_allowed

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        assert_public_http_url(newurl, allow_private=self._allow_private)
        host = urllib.parse.urlparse(newurl).hostname or ""
        if self._host_allowed is not None and not self._host_allowed(host):
            raise UnsafeURLError(f"Redirect to {host!r}, which is not in SAKTHAI_EGRESS_ALLOW")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_public(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = 15.0,
    max_bytes: int = DEFAULT_MAX_BYTES,
    allow_private: bool = False,
    redirect_host_allowed: Callable[[str], bool] | None = None,
    opener: urllib.request.OpenerDirector | None = None,
) -> FetchedPage:
    """GET ``url`` under the public-URL policy and return at most ``max_bytes`` of the body.

    Redirects are followed (at most five) and each hop is validated. Credential
    headers are refused because a redirect would forward them to another host.
    ``redirect_host_allowed`` further limits which hosts a redirect may lead to.
    ``opener`` exists so tests can avoid the network.
    """
    assert_public_http_url(url, allow_private=allow_private)
    request_headers = dict(headers or {})
    if any(name.lower() in _CREDENTIAL_HEADERS for name in request_headers):
        raise ValueError(
            "fetch_public does not send credential headers (redirects would forward them)"
        )

    active = opener or urllib.request.build_opener(
        _ValidatingRedirectHandler(allow_private=allow_private, host_allowed=redirect_host_allowed)
    )
    request = urllib.request.Request(url, headers=request_headers)
    # The scheme and address were validated above, and are again on every redirect hop.
    with active.open(request, timeout=timeout) as response:  # nosec B310
        return FetchedPage(
            status=response.status,
            body=response.read(max_bytes),
            final_url=response.geturl(),
        )
