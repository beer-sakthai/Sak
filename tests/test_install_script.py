"""install.sh — the one-line installer. Run hermetically against a fake `uv`."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "install.sh"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")

_FAKE_UV = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_UV_LOG"
case "$1 $2" in
  "--version ") echo "uv 0.0.0-fake" ;;
  "tool dir") echo "$FAKE_TOOL_BIN" ;;
esac
exit 0
"""


@pytest.fixture
def sandbox(tmp_path: Path) -> dict[str, str]:
    """An env whose PATH finds a fake `uv` first and the system tools after it."""
    fake_bin = tmp_path / "fakebin"
    fake_bin.mkdir()
    uv = fake_bin / "uv"
    uv.write_text(_FAKE_UV, encoding="utf-8")
    uv.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    return {
        "PATH": f"{fake_bin}:/usr/bin:/bin",
        "HOME": str(home),
        "FAKE_UV_LOG": str(tmp_path / "uv.log"),
        "FAKE_TOOL_BIN": str(fake_bin),
        "GIT_CONFIG_NOSYSTEM": "1",
    }


def _run(
    env: dict[str, str], *args: str, stdin_script: bool = False
) -> subprocess.CompletedProcess[str]:
    if stdin_script:
        cmd = ["bash", "-s", "--", *args]
        source = SCRIPT.read_text(encoding="utf-8")
    else:
        cmd = ["bash", str(SCRIPT), *args]
        source = None
    return subprocess.run(  # noqa: S603 — fixed argv, test-only
        cmd, input=source, capture_output=True, text=True, env=env, timeout=60, check=False
    )


def _uv_calls(env: dict[str, str]) -> list[str]:
    log = Path(env["FAKE_UV_LOG"])
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def _make_origin(tmp_path: Path) -> Path:
    """A local git repo shaped like a Sak checkout, to clone from."""
    origin = tmp_path / "origin"
    (origin / "personas" / "sakthai").mkdir(parents=True)
    (origin / "personas" / "sakthai" / "__init__.py").write_text("", encoding="utf-8")
    git = ["git", "-C", str(origin), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "init", "-q", "-b", "main", str(origin)], check=True)  # noqa: S603,S607
    subprocess.run([*git, "add", "."], check=True)  # noqa: S603
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)  # noqa: S603
    return origin


def test_install_script_syntax() -> None:
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)  # noqa: S603,S607
    assert os.access(SCRIPT, os.X_OK)


def test_install_from_checkout_installs_that_checkout(sandbox: dict[str, str]) -> None:
    result = _run(sandbox, "--skip-setup")
    assert result.returncode == 0, result.stderr
    assert f"tool install --force --editable {REPO_ROOT}" in _uv_calls(sandbox)
    assert "sak setup" in result.stdout


def test_piped_install_clones_then_updates(sandbox: dict[str, str], tmp_path: Path) -> None:
    target = tmp_path / "Sak"
    env = {**sandbox, "SAK_REPO_URL": str(_make_origin(tmp_path)), "SAK_INSTALL_DIR": str(target)}

    first = _run(env, "--skip-setup", stdin_script=True)
    assert first.returncode == 0, first.stderr
    assert (target / ".git").is_dir()
    assert f"tool install --force --editable {target}" in _uv_calls(env)

    second = _run(env, "--skip-setup", stdin_script=True)
    assert second.returncode == 0, second.stderr
    assert "Updating" in second.stdout


def test_install_refuses_non_git_install_dir(sandbox: dict[str, str], tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "keep.txt").write_text("mine", encoding="utf-8")
    result = _run({**sandbox, "SAK_INSTALL_DIR": str(plain)}, "--skip-setup", stdin_script=True)
    assert result.returncode != 0
    assert str(plain) in result.stderr
    assert (plain / "keep.txt").read_text(encoding="utf-8") == "mine"
    assert not any("tool install" in c for c in _uv_calls(sandbox))


def test_install_rejects_unknown_option(sandbox: dict[str, str]) -> None:
    result = _run(sandbox, "--bogus")
    assert result.returncode == 2
    assert "--bogus" in result.stderr


def _fake_uv_installer(sandbox: dict[str, str]) -> str:
    """Replace `uv` with a `curl` that writes a fake installer to its `-o` file; return its body."""
    fake_bin = Path(sandbox["FAKE_TOOL_BIN"])
    uv_body = (fake_bin / "uv").read_text(encoding="utf-8")
    (fake_bin / "uv").unlink()
    # The fake uv installer drops the fake uv into ~/.local/bin, as the real one does.
    installer = (
        'mkdir -p "$HOME/.local/bin"\n'
        "cat > \"$HOME/.local/bin/uv\" <<'EOU'\n" + uv_body + "EOU\n"
        'chmod +x "$HOME/.local/bin/uv"\n'
    )
    curl = fake_bin / "curl"
    curl.write_text(
        '#!/usr/bin/env bash\nout="${@: -1}"\ncat > "$out" <<\'EOS\'\n' + installer + "EOS\n",
        encoding="utf-8",
    )
    curl.chmod(0o755)
    return installer


def test_install_fetches_uv_when_missing(sandbox: dict[str, str], tmp_path: Path) -> None:
    """No `uv` on PATH: the hash-verified installer runs, then the new `uv` is used."""
    installer = _fake_uv_installer(sandbox)
    sandbox["SAK_UV_INSTALLER_SHA256"] = hashlib.sha256(installer.encode()).hexdigest()
    result = _run(sandbox, "--skip-setup")
    assert result.returncode == 0, result.stderr
    assert any(c.startswith("tool install") for c in _uv_calls(sandbox))


def test_install_refuses_uv_installer_with_wrong_checksum(
    sandbox: dict[str, str], tmp_path: Path
) -> None:
    """A uv installer whose sha256 differs from the pin is never run."""
    _fake_uv_installer(sandbox)
    result = _run(sandbox, "--skip-setup")
    assert result.returncode != 0
    assert "checksum mismatch" in result.stderr
    assert not (Path(sandbox["HOME"]) / ".local" / "bin" / "uv").exists()
