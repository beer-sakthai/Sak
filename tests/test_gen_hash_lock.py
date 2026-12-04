"""Unit tests for scripts/gen_hash_lock.py (multi-platform hash lockfile generator)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from scripts import gen_hash_lock


def test_parse_extracts_hashes_via_comments_and_warns_on_version_mismatch(
    capsys: pytest.CaptureFixture[str],
) -> None:
    sample = """# header comment
FooPkg==1.2.3 \\
    --hash=sha256:aaa111 \\
    --hash=sha256:bbb222
    # via -r requirements.in

foopkg==1.2.4 \\
    --hash=sha256:ccc333
"""
    entries = gen_hash_lock.parse(sample)
    assert list(entries.keys()) == ["foopkg"]
    assert entries["foopkg"]["version"] == "1.2.3"
    assert entries["foopkg"]["hashes"] == {"sha256:aaa111", "sha256:bbb222", "sha256:ccc333"}
    assert entries["foopkg"]["via"] == ["# via -r requirements.in"]
    assert "WARNING: foopkg resolved to 1.2.3" in capsys.readouterr().err


def test_validators_accept_valid_inputs_and_reject_bad_values(tmp_path: Path) -> None:
    req = tmp_path / "req.in"
    req.write_text("click==8.1.7\n", encoding="utf-8")
    con = tmp_path / "constraints.txt"
    con.write_text("click==8.1.7\n", encoding="utf-8")

    gen_hash_lock._validate_req_file(str(req))
    gen_hash_lock._validate_constraints([str(con)])
    gen_hash_lock._validate_platform("x86_64-unknown-linux-gnu")
    gen_hash_lock._validate_python_version("3.12")
    gen_hash_lock._validate_python_version("3.12.5")
    gen_hash_lock._validate_url("https://pypi.org/simple", "index-url")
    gen_hash_lock._validate_url("http://mirror.local:8080/simple", "extra-index-url")

    with pytest.raises(ValueError, match="req_file"):
        gen_hash_lock._validate_req_file("")
    with pytest.raises(FileNotFoundError):
        gen_hash_lock._validate_req_file(str(tmp_path / "missing.in"))

    with pytest.raises(ValueError, match="constraint"):
        gen_hash_lock._validate_constraints([""])
    with pytest.raises(FileNotFoundError):
        gen_hash_lock._validate_constraints([str(tmp_path / "missing.txt")])

    for bad_plat in ("", "linux;rm -rf /", "bad platform"):
        with pytest.raises(ValueError, match="invalid platform"):
            gen_hash_lock._validate_platform(bad_plat)

    for bad_py in ("", "3", "3.11.2.1", "3.11;id"):
        with pytest.raises(ValueError, match="invalid python version"):
            gen_hash_lock._validate_python_version(bad_py)

    for bad_url in ("", "file:///etc/passwd", "ftp://pypi.org/simple", "https://"):
        with pytest.raises(ValueError, match="invalid index-url"):
            gen_hash_lock._validate_url(bad_url, "index-url")


def test_compile_for_platform_builds_command_and_handles_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    req = tmp_path / "req.in"
    req.write_text("click\n", encoding="utf-8")
    con = tmp_path / "c.txt"
    con.write_text("click==8.1.7\n", encoding="utf-8")

    recorded: list[list[str]] = []

    def _fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
        recorded.append(cmd)
        return MagicMock(returncode=0, stdout="click==8.1.7 \\\n    --hash=sha256:111\n", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_run)
    out = gen_hash_lock.compile_for_platform(
        req_file=str(req),
        platform="x86_64-unknown-linux-gnu",
        python_version="3.11",
        index_url="https://pypi.org/simple",
        extra_index_url=["https://download.pytorch.org/whl/cpu"],
        index_strategy="unsafe-best-match",
        constraints=[str(con)],
    )
    assert "click==8.1.7" in out
    cmd = recorded[0]
    assert cmd[:4] == ["uv", "pip", "compile", str(req)]
    assert "--index-url" in cmd and "https://pypi.org/simple" in cmd
    assert "--extra-index-url" in cmd and "https://download.pytorch.org/whl/cpu" in cmd
    assert "--index-strategy" in cmd and "unsafe-best-match" in cmd
    assert "--constraints" in cmd and str(con) in cmd

    def _fail_run(cmd: list[str], **kwargs: object) -> MagicMock:
        return MagicMock(returncode=2, stdout="", stderr="resolver failed")

    monkeypatch.setattr(subprocess, "run", _fail_run)
    with pytest.raises(SystemExit, match="uv pip compile failed"):
        gen_hash_lock.compile_for_platform(
            req_file=str(req),
            platform="aarch64-apple-darwin",
            python_version="3.11",
            index_url=None,
            extra_index_url=None,
            index_strategy=None,
            constraints=None,
        )
    assert "resolver failed" in capsys.readouterr().err


def test_main_merges_multi_platform_hashes_and_avoids_trailing_blank_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    req = tmp_path / "req.in"
    req.write_text("alpha\n", encoding="utf-8")
    out_lock = tmp_path / "out.lock"

    platform_outputs = {
        "x86_64-unknown-linux-gnu": (
            "alpha==1.0.0 \\\n    --hash=sha256:linux_h\n"
            "linuxonly==0.1.0 \\\n    --hash=sha256:lo_h\n"
        ),
        "aarch64-apple-darwin": (
            "alpha==1.0.0 \\\n    --hash=sha256:mac_h\nmaconly==0.2.0 \\\n    --hash=sha256:mo_h\n"
        ),
    }

    monkeypatch.setattr(
        gen_hash_lock,
        "compile_for_platform",
        lambda _req, plat, *_args: platform_outputs[plat],
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "gen_hash_lock.py",
            str(req),
            str(out_lock),
            "--platform",
            "x86_64-unknown-linux-gnu",
            "--platform",
            "aarch64-apple-darwin",
            "--python-version",
            "3.12",
        ],
    )

    gen_hash_lock.main()
    err = capsys.readouterr().err
    assert "NOTE: package set differs" in err
    assert "Wrote 3 packages" in err

    content = out_lock.read_text(encoding="utf-8")
    assert "alpha==1.0.0 \\" in content
    assert "--hash=sha256:linux_h" in content
    assert "--hash=sha256:mac_h" in content
    # Must end with a single newline, never "\n\n" (whitespace gate contract)
    assert content.endswith("\n") and not content.endswith("\n\n")
