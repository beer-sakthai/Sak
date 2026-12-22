"""Edge cases for the write sandbox roots and diff preview in ``agent/tools.py``.

``_allowed_write_roots`` decides where ``write_file`` and ``edit_file`` may
write. A path that cannot be resolved must be skipped, not crash the tool, and
a blanket "allow everything" token must never widen the roots. The diff preview
must count changed lines, and it must not glue a last line without a newline
onto the next diff line (strict xfail until that is fixed).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from sakthai.agent import tools as tools_mod

_REAL_RESOLVE = Path.resolve


def _fail_resolve_for(bad: str):  # type: ignore[no-untyped-def]
    def _resolve(self: Path, *args: object, **kwargs: object) -> Path:
        if str(self) == bad:
            raise OSError("cannot resolve")
        return _REAL_RESOLVE(self, *args, **kwargs)

    return _resolve


def test_unresolvable_cwd_is_skipped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SAKTHAI_WRITE_ALLOW", raising=False)
    monkeypatch.setattr(Path, "cwd", classmethod(lambda cls: Path("/no-such-cwd")))
    monkeypatch.setattr(Path, "resolve", _fail_resolve_for("/no-such-cwd"))

    assert tools_mod._allowed_write_roots() == []


def test_unresolvable_allow_token_is_skipped_and_others_kept(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    good = tmp_path / "good"
    good.mkdir()
    monkeypatch.setenv("SAKTHAI_WRITE_ALLOW", "/no-such-token" + os.pathsep + str(good))
    monkeypatch.setattr(Path, "resolve", _fail_resolve_for("/no-such-token"))

    roots = tools_mod._allowed_write_roots()

    assert _REAL_RESOLVE(good) in roots
    assert all(str(root) != "/no-such-token" for root in roots)


@pytest.mark.parametrize("token", ["*", "all", "TRUE", "yes", ""])
def test_blanket_allow_tokens_never_widen_roots(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, token: str
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SAKTHAI_WRITE_ALLOW", token)

    roots = tools_mod._allowed_write_roots()

    assert roots == [_REAL_RESOLVE(tmp_path)]


def test_changed_line_is_counted_in_diff_preview() -> None:
    diff_text, added, removed = tools_mod._compute_unified_diff("a\nb\n", "a\nc\n", "f.txt")

    assert diff_text.startswith("--- a/f.txt\n+++ b/f.txt\n")
    assert "-b\n" in diff_text
    assert "+c\n" in diff_text
    assert (added, removed) == (1, 1)


def test_diff_lines_are_newline_terminated_without_trailing_newline() -> None:
    diff_text, _, _ = tools_mod._compute_unified_diff("a\nb", "a\nc", "f.txt")

    assert "-b\n" in diff_text
    assert "+c\n" in diff_text
    assert "-b+c" not in diff_text


def test_newline_only_change_is_marked_like_gnu_diff() -> None:
    # Without the marker, "-b\n+b\n" would read as no change at all.
    diff_text, added, removed = tools_mod._compute_unified_diff("a\nb", "a\nb\n", "f.txt")

    assert "-b\n\\ No newline at end of file\n+b\n" in diff_text
    assert diff_text.endswith("\n")
    assert (added, removed) == (1, 1)


def test_identical_content_produces_no_diff() -> None:
    assert tools_mod._compute_unified_diff("x\n", "x\n", "f.txt") == ("", 0, 0)
