"""Tests for sakthai.giturl — user-supplied git URL validation."""

from __future__ import annotations

import pytest

from sakthai.giturl import validate_git_url


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/user/repo.git",
        "http://internal.host/repo.git",
        "ssh://git@github.com/user/repo.git",
        "git://example.com/repo.git",
        "file:///srv/git/repo.git",
        "git@github.com:user/repo.git",  # scp-style
        "/srv/git/local-repo",  # plain absolute path
        "../sibling/repo",  # plain relative path
        "ssh://[::1]/repo.git",  # IPv6 host must not trip the helper check
    ],
)
def test_accepts_safe_urls(url: str) -> None:
    assert validate_git_url(url) == url


def test_strips_surrounding_whitespace() -> None:
    assert validate_git_url("  https://example.com/repo.git ") == "https://example.com/repo.git"


@pytest.mark.parametrize("url", ["", "   "])
def test_rejects_empty(url: str) -> None:
    with pytest.raises(ValueError, match="git URL must be a non-empty string") as exc:
        validate_git_url(url)
    assert str(exc.value) == "git URL must be a non-empty string"


def test_scheme_is_taken_from_first_separator_only() -> None:
    # A second "://" inside the path must not change the scheme check.
    url = "https://example.com/a://b"
    assert validate_git_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "-oProxyCommand=evil",
        "--upload-pack=touch /tmp/pwned",
    ],
)
def test_rejects_option_smuggling(url: str) -> None:
    with pytest.raises(ValueError, match="start with '-'"):
        validate_git_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "ext::sh -c 'touch /tmp/pwned'",
        "fd::17",
    ],
)
def test_rejects_remote_helper_transports(url: str) -> None:
    with pytest.raises(ValueError, match="remote-helper"):
        validate_git_url(url)


@pytest.mark.parametrize("url", ["ftp://example.com/repo.git", "gopher://example.com/repo"])
def test_rejects_unknown_schemes(url: str) -> None:
    with pytest.raises(ValueError, match="unsupported git URL scheme"):
        validate_git_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/repo.git",
        "https://example.com/repo.git",
        "ssh://git@example.com/repo.git",
        "git://example.com/repo.git",
        "file:///srv/git/repo.git",
    ],
)
def test_accepts_each_allowed_scheme(url: str) -> None:
    # The scheme allowlist is exactly {http, https, ssh, git, file}: every
    # member is accepted verbatim.
    assert validate_git_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "HTTP://example.com/repo.git",
        "HTTPS://example.com/repo.git",
        "SSH://git@example.com/repo.git",
        "GIT://example.com/repo.git",
        "FILE:///srv/git/repo.git",
    ],
)
def test_scheme_allowlist_is_case_insensitive(url: str) -> None:
    # The scheme is lowercased before the allowlist check, so uppercase
    # spellings of allowed schemes pass and are returned unmodified.
    assert validate_git_url(url) == url


@pytest.mark.parametrize(
    "url, scheme",
    [
        ("FTP://example.com/repo.git", "ftp"),
        ("Gopher://example.com/repo", "gopher"),
        ("JAVASCRIPT://example.com/x", "javascript"),
    ],
)
def test_rejects_disallowed_scheme_case_insensitively(url: str, scheme: str) -> None:
    # An uppercase disallowed scheme must still be rejected, and the error
    # names the lowercased scheme (proving the .lower() normalization ran).
    with pytest.raises(ValueError, match="unsupported git URL scheme") as exc:
        validate_git_url(url)
    assert f"unsupported git URL scheme {scheme!r}: {url!r}" == str(exc.value)


def test_scheme_is_taken_from_first_separator_on_reject_too() -> None:
    # First "://" decides the scheme in both directions: an allowed scheme
    # anywhere later must not rescue a disallowed leading scheme, and a
    # disallowed scheme later must not sink an allowed leading one.
    with pytest.raises(ValueError, match="unsupported git URL scheme 'ftp'"):
        validate_git_url("ftp://example.com/a://https://b")
    assert validate_git_url("https://example.com/a://ftp://b") == "https://example.com/a://ftp://b"


@pytest.mark.parametrize(
    "url",
    [
        "git@github.com:user/repo.git",
        "user@host.example:path/to/repo.git",
        "host.example:repo.git",  # scp-style single colon is not a helper transport
        "a:b",
    ],
)
def test_scp_style_single_colon_addresses_pass_through(url: str) -> None:
    # No "://" and no consecutive "::": these are scp-style addresses or local
    # paths, not remote-helper transports.
    assert validate_git_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "a::b",  # shortest possible helper transport
        "EXT::sh -c 'touch /tmp/pwned'",  # helper names are case-insensitive letters
        "git+ssh::example.com/repo",  # + . - are valid helper-name characters
        "fd::17",
    ],
)
def test_rejects_helper_transport_boundaries(url: str) -> None:
    with pytest.raises(ValueError, match="remote-helper"):
        validate_git_url(url)


@pytest.mark.parametrize("ws", ["", " ", "\t", "\n", "\r\n ", "   \t\r\n  "])
def test_rejects_whitespace_only(ws: str) -> None:
    with pytest.raises(ValueError, match="git URL must be a non-empty string") as exc:
        validate_git_url(ws)
    assert str(exc.value) == "git URL must be a non-empty string"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("  https://example.com/repo.git  ", "https://example.com/repo.git"),
        ("\t\n\rhttps://example.com/repo.git\r\n", "https://example.com/repo.git"),
        ("\t git@github.com:user/repo.git \n", "git@github.com:user/repo.git"),
    ],
)
def test_strips_all_surrounding_whitespace(raw: str, expected: str) -> None:
    assert validate_git_url(raw) == expected


def test_dash_check_runs_after_stripping() -> None:
    # Leading whitespace must not hide an option-smuggling dash.
    with pytest.raises(ValueError, match="start with '-'") as exc:
        validate_git_url("   --upload-pack=touch /tmp/pwned")
    assert str(exc.value) == "git URL must not start with '-': '--upload-pack=touch /tmp/pwned'"


def test_error_messages_are_exact() -> None:
    # Pin the exact message text of every rejection so message mutations die.
    cases = [
        ("", "git URL must be a non-empty string"),
        ("-x", "git URL must not start with '-': '-x'"),
        ("ext::sh -c x", "git remote-helper transport URLs are not allowed: 'ext::sh -c x'"),
        (
            "ftp://example.com/repo.git",
            "unsupported git URL scheme 'ftp': 'ftp://example.com/repo.git'",
        ),
    ]
    for url, message in cases:
        with pytest.raises(ValueError) as exc:
            validate_git_url(url)
        assert str(exc.value) == message


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/repo.git\nfoo",
        "https://example.com/a\rb",
        "https://example.com/a\x00b",
        "https://example.com/a\x7fb",
        "git@github.com:user/re\tpo.git",
    ],
)
def test_rejects_embedded_control_characters(url: str) -> None:
    # Surrounding whitespace is stripped, but a control character inside the
    # value is never part of a legitimate URL.
    with pytest.raises(ValueError, match="control characters"):
        validate_git_url(url)


def test_control_character_error_message_is_exact() -> None:
    url = "https://example.com/a\nb"
    with pytest.raises(ValueError) as exc:
        validate_git_url(url)
    assert str(exc.value) == f"git URL must not contain control characters: {url!r}"


@pytest.mark.parametrize("url", ["1ext::sh -c id", "9p::host", "0::x"])
def test_rejects_digit_led_helper_transports(url: str) -> None:
    # Git's own URL-scheme check accepts a digit as the first character.
    with pytest.raises(ValueError, match="remote-helper"):
        validate_git_url(url)
