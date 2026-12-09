"""Tests for sakthai.netsafe: scheme allow-list, public-address check, validated redirects."""

from __future__ import annotations

import http.client
import io
import itertools
import socket
import urllib.parse
import urllib.request
from email.message import Message
from typing import Any
from unittest.mock import patch

import pytest

from sakthai import netsafe
from sakthai.netsafe import FetchedPage, UnsafeURLError, assert_public_http_url, fetch_public

PUBLIC_V4 = "93.184.216.34"
PUBLIC_V6 = "2606:2800:220:1:248:1893:25c8:1946"


def _resolve(*addresses: str) -> Any:
    """Patch socket.getaddrinfo to resolve every host to ``addresses``."""
    infos = [
        (socket.AF_INET6 if ":" in addr else socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, 0))
        for addr in addresses
    ]
    return patch("socket.getaddrinfo", return_value=infos)


def _no_dns() -> Any:
    return patch("socket.getaddrinfo", side_effect=AssertionError("DNS must not be consulted"))


class _FakeResponse:
    def __init__(self, data: bytes, status: int = 200, url: str = "https://a.example/final"):
        self._data = data
        self.status = status
        self._url = url

    def read(self, amt: int | None = None) -> bytes:
        return self._data if amt is None else self._data[:amt]

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _FakeOpener:
    def __init__(self, response: _FakeResponse) -> None:
        self.response = response
        self.requests: list[tuple[urllib.request.Request, float | None]] = []

    def open(self, request: urllib.request.Request, timeout: float | None = None) -> _FakeResponse:
        self.requests.append((request, timeout))
        return self.response


# -- assert_public_http_url: scheme and shape -------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/hostname",
        "ftp://h.example/x",
        "gopher://h.example/",
        "data:text/plain,x",
        "javascript:alert(1)",
    ],
)
def test_rejects_non_http_schemes(url: str) -> None:
    with _no_dns(), pytest.raises(ValueError, match="Unsupported URL scheme"):
        assert_public_http_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "http://exa mple.com/",
        "http://a.example\\@127.0.0.1/",
        "http://a.example/\nx",
        "http://a.example/\tx",
        "http://",
        "http:///path",
        "http://a.example:99999/",
    ],
)
def test_rejects_malformed_urls(url: str) -> None:
    with _no_dns(), pytest.raises(ValueError):
        assert_public_http_url(url)


def test_non_string_url_is_rejected() -> None:
    with pytest.raises(ValueError):
        assert_public_http_url(None)  # type: ignore[arg-type]


@pytest.mark.parametrize("allow_private", [False, True])
@pytest.mark.parametrize(
    "url",
    [
        # urllib percent-decodes the host before dialing: these open 127.0.0.1.nip.io,
        # localhost and a.b, while urlparse (and so a DNS check) sees the escaped text.
        "http://%31%32%37.0.0.1.nip.io/",
        "http://%6c%6f%63%61%6c%68%6f%73%74/",
        "http://a%2eb.example/",
        "http://[fe80::1%25eth0]/",
        # urllib does not understand userinfo either, so the dialed name is not the judged one.
        "http://127.0.0.1@public.example/",
        "http://user:pw@public.example/",
    ],
)
def test_rejects_hosts_that_urllib_would_read_differently(url: str, allow_private: bool) -> None:
    # Wildcard DNS can answer a public address for the escaped text, which is what made
    # this a bypass: the address check passes, then urllib dials the decoded name.
    with _resolve(PUBLIC_V4), pytest.raises(ValueError, match="percent-escapes or credentials"):
        assert_public_http_url(url, allow_private=allow_private)


def test_validated_host_is_the_host_urllib_dials() -> None:
    """Whatever the validator accepts, urllib must dial exactly the host that was judged."""
    pieces = ["a", ".", "%41", "@", ":", "[", "]", "#", "?", "/", "ü"]
    accepted = 0
    with _resolve(PUBLIC_V4):
        for length in range(1, 5):
            for parts in itertools.product(pieces, repeat=length):
                url = "http://" + "".join(parts) + "/p"
                try:
                    assert_public_http_url(url)
                except (ValueError, UnsafeURLError):
                    continue
                try:
                    dialed = http.client.HTTPConnection(urllib.request.Request(url).host).host
                except (ValueError, http.client.InvalidURL):
                    continue  # urllib refuses to dial it at all
                judged = urllib.parse.urlparse(url).hostname
                assert judged is not None, url
                assert dialed.lower().strip("[]") == judged.lower().strip("[]"), url
                accepted += 1
    assert accepted > 100  # the corpus really does exercise accepted URLs


# -- assert_public_http_url: destination policy ------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "192.168.1.5",
        "169.254.169.254",
        "100.64.0.1",  # CGNAT, not globally reachable
        "0.0.0.0",  # noqa: S104 - the point of the test
        "224.0.0.1",  # multicast
        "::1",
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
        "fe80::1",
        # NAT64 well-known prefix: judged by the IPv4 address it embeds, because
        # `is_global` calls the whole /96 global.
        "64:ff9b::7f00:1",  # 127.0.0.1
        "64:ff9b::a00:5",  # 10.0.0.5
        "64:ff9b::a9fe:a9fe",  # 169.254.169.254
        # Deprecated IPv4-compatible form: `is_global` is true for these too.
        "::7f00:1",
        "::a00:5",
    ],
)
def test_blocks_non_public_resolved_addresses(address: str) -> None:
    with _resolve(address), pytest.raises(UnsafeURLError, match="Private/loopback URL blocked"):
        assert_public_http_url("http://attacker.example/x")


@pytest.mark.parametrize(
    "url",
    ["http://localhost/", "http://127.0.0.1:8080/", "http://printer.local/", "http://a.internal/"],
)
def test_blocks_local_names_without_resolving(url: str) -> None:
    with _no_dns(), pytest.raises(UnsafeURLError):
        assert_public_http_url(url)


def test_blocks_decimal_ip_host_that_resolves_to_loopback() -> None:
    with _resolve("127.0.0.1"), pytest.raises(UnsafeURLError):
        assert_public_http_url("http://2130706433/")


def test_blocks_host_with_one_private_address_among_public_ones() -> None:
    with _resolve(PUBLIC_V4, "10.0.0.7"), pytest.raises(UnsafeURLError):
        assert_public_http_url("https://rebind.example/")


def test_blocks_unresolvable_host() -> None:
    with (
        patch("socket.getaddrinfo", side_effect=socket.gaierror("nope")),
        pytest.raises(UnsafeURLError, match="Unable to safely resolve"),
    ):
        assert_public_http_url("https://nowhere.example/")


@pytest.mark.parametrize(
    "address",
    [PUBLIC_V4, PUBLIC_V6, "64:ff9b::808:808"],  # last: 8.8.8.8 behind the NAT64 prefix
)
def test_allows_public_addresses(address: str) -> None:
    with _resolve(address):
        assert_public_http_url("https://news.example/feed")


def test_unsafe_url_error_is_a_permission_error() -> None:
    assert issubclass(UnsafeURLError, PermissionError)


def test_allow_private_skips_address_checks_only() -> None:
    with _no_dns():
        assert_public_http_url("http://127.0.0.1:8080/metrics", allow_private=True)
        assert_public_http_url("http://localhost/", allow_private=True)
        with pytest.raises(ValueError, match="Unsupported URL scheme"):
            assert_public_http_url("file:///etc/hostname", allow_private=True)


def test_error_text_never_contains_url_secrets() -> None:
    # Userinfo is refused outright; a token in the query string reaches the policy error.
    with _no_dns(), pytest.raises(ValueError) as userinfo:
        assert_public_http_url("http://user:hunter2pw@127.0.0.1/")
    assert "hunter2pw" not in str(userinfo.value)
    with _no_dns(), pytest.raises(UnsafeURLError) as query_token:
        assert_public_http_url("http://127.0.0.1/?token=hunter2pw")
    assert "hunter2pw" not in str(query_token.value)


# -- redirects -----------------------------------------------------------------


def _redirect(handler: Any, newurl: str) -> Any:
    request = urllib.request.Request("https://a.example/start")
    return handler.redirect_request(request, io.BytesIO(), 302, "Found", Message(), newurl)


def test_redirect_to_link_local_metadata_address_is_blocked() -> None:
    handler = netsafe._ValidatingRedirectHandler(allow_private=False)
    with _resolve("169.254.169.254"), pytest.raises(UnsafeURLError):
        _redirect(handler, "http://metadata.example/latest/meta-data/")


def test_redirect_to_file_scheme_is_blocked() -> None:
    handler = netsafe._ValidatingRedirectHandler(allow_private=False)
    with _no_dns(), pytest.raises(ValueError, match="Unsupported URL scheme"):
        _redirect(handler, "file:///etc/passwd")


def test_scheme_relative_redirect_to_loopback_is_blocked_through_stdlib_flow() -> None:
    handler = netsafe._ValidatingRedirectHandler(allow_private=False)
    request = urllib.request.Request("https://a.example/start")
    headers = Message()
    headers["Location"] = "//127.0.0.1/x"
    with _no_dns(), pytest.raises(UnsafeURLError):
        handler.http_error_302(request, io.BytesIO(), 302, "Found", headers)


def test_public_to_public_redirect_is_delegated_to_the_stdlib() -> None:
    handler = netsafe._ValidatingRedirectHandler(allow_private=False)
    with _resolve(PUBLIC_V4):
        followed = _redirect(handler, "https://b.example/next")
    assert isinstance(followed, urllib.request.Request)
    assert followed.full_url == "https://b.example/next"


def test_redirect_to_private_host_is_allowed_when_allow_private() -> None:
    handler = netsafe._ValidatingRedirectHandler(allow_private=True)
    with _no_dns():
        followed = _redirect(handler, "http://localhost:9000/next")
    assert followed.full_url == "http://localhost:9000/next"


# -- fetch_public ---------------------------------------------------------------


def test_fetch_public_returns_status_final_url_and_body() -> None:
    opener = _FakeOpener(_FakeResponse(b"hello", status=203, url="https://a.example/landed"))
    with _resolve(PUBLIC_V4):
        page = fetch_public(
            "https://a.example/",
            headers={"User-Agent": "t/1"},
            timeout=7.5,
            opener=opener,  # type: ignore[arg-type]
        )
    assert page == FetchedPage(status=203, body=b"hello", final_url="https://a.example/landed")
    (request, timeout) = opener.requests[0]
    assert timeout == 7.5
    assert request.get_header("User-agent") == "t/1"


def test_fetch_public_truncates_body_at_max_bytes() -> None:
    opener = _FakeOpener(_FakeResponse(b"x" * 100))
    with _resolve(PUBLIC_V4):
        page = fetch_public(
            "https://a.example/",
            max_bytes=10,
            opener=opener,  # type: ignore[arg-type]
        )
    assert page.body == b"x" * 10


def test_fetch_public_validates_before_opening() -> None:
    opener = _FakeOpener(_FakeResponse(b"secret"))
    with pytest.raises(UnsafeURLError):
        fetch_public("http://127.0.0.1:9/", opener=opener)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        fetch_public("file:///etc/hostname", opener=opener)  # type: ignore[arg-type]
    assert opener.requests == []


@pytest.mark.parametrize("header", ["Authorization", "cookie", "Proxy-Authorization"])
def test_fetch_public_refuses_credential_headers(header: str) -> None:
    opener = _FakeOpener(_FakeResponse(b""))
    with _resolve(PUBLIC_V4), pytest.raises(ValueError, match="credential"):
        fetch_public(
            "https://a.example/",
            headers={header: "x"},
            opener=opener,  # type: ignore[arg-type]
        )
    assert opener.requests == []


def test_default_opener_validates_every_redirect_hop() -> None:
    with _resolve(PUBLIC_V4), patch("urllib.request.build_opener") as build:
        build.return_value.open.return_value = _FakeResponse(b"ok")
        page = fetch_public("https://a.example/", allow_private=False)
    handler = build.call_args.args[0]
    assert isinstance(handler, netsafe._ValidatingRedirectHandler)
    assert handler.max_redirections == 5
    assert page.body == b"ok"


# -- redirects through urllib's real machinery ---------------------------------

_REDIRECT_TO_INTERNAL = (
    b"HTTP/1.1 302 Found\r\nLocation: http://internal.example/secret\r\n"
    b"Content-Length: 0\r\nConnection: close\r\n\r\n"
)
_REDIRECT_TO_B = (
    b"HTTP/1.1 302 Found\r\nLocation: http://b.example/next\r\n"
    b"Content-Length: 0\r\nConnection: close\r\n\r\n"
)
_REDIRECT_TO_ENCODED_HOST = (
    b"HTTP/1.1 302 Found\r\nLocation: http://%31%32%37.0.0.1.nip.io/secret\r\n"
    b"Content-Length: 0\r\nConnection: close\r\n\r\n"
)
_SECRET_PAGE = b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\nConnection: close\r\n\r\nTOP SECRET"


class _ScriptedSocket:
    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    def sendall(self, data: bytes) -> None:
        return None

    def makefile(self, *args: Any, **kwargs: Any) -> io.BytesIO:
        return io.BytesIO(self._raw)

    def close(self) -> None:
        return None


def _scripted_http(script: dict[str, bytes]) -> tuple[Any, list[str]]:
    """An HTTPConnection that answers from ``script`` and records which hosts it dialed."""
    import http.client

    dialed: list[str] = []

    class Connection(http.client.HTTPConnection):
        def connect(self) -> None:
            dialed.append(self.host)
            self.sock = _ScriptedSocket(script[self.host])  # type: ignore[assignment]

    return Connection, dialed


def _resolve_hosts(mapping: dict[str, str]) -> Any:
    def fake(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (mapping[host], port))]

    return patch("socket.getaddrinfo", side_effect=fake)


def test_redirect_into_a_private_host_is_refused_before_dialing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    connection, dialed = _scripted_http(
        {"public.example": _REDIRECT_TO_INTERNAL, "internal.example": _SECRET_PAGE}
    )
    hosts = {"public.example": PUBLIC_V4, "internal.example": "10.0.0.5"}
    with (
        _resolve_hosts(hosts),
        patch("http.client.HTTPConnection", connection),
        pytest.raises(UnsafeURLError),
    ):
        fetch_public("http://public.example/start")
    assert dialed == ["public.example"]


def test_public_redirect_chain_is_followed_and_reports_the_final_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    connection, dialed = _scripted_http({"a.example": _REDIRECT_TO_B, "b.example": _SECRET_PAGE})
    hosts = {"a.example": PUBLIC_V4, "b.example": PUBLIC_V4}
    with _resolve_hosts(hosts), patch("http.client.HTTPConnection", connection):
        page = fetch_public("http://a.example/start")
    assert dialed == ["a.example", "b.example"]
    assert page.body == b"TOP SECRET"
    assert page.final_url == "http://b.example/next"


def test_redirect_to_a_percent_encoded_host_is_refused_before_dialing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    connection, dialed = _scripted_http({"public.example": _REDIRECT_TO_ENCODED_HOST})
    with (
        _resolve_hosts({"public.example": PUBLIC_V4}),
        patch("http.client.HTTPConnection", connection),
        pytest.raises(ValueError, match="percent-escapes or credentials"),
    ):
        fetch_public("http://public.example/start")
    assert dialed == ["public.example"]
