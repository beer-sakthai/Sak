"""Negative security tests for PatchFlow repository path confinement (SEC-25)."""

from __future__ import annotations

from pathlib import Path

import pytest

from sakthai.memory.session_store import FileSessionStore
from services.patchflow.src.engine import PatchFlowEngine
from services.patchflow.src.gate import AntiGamingGate
from services.patchflow.src.generator import PatchCandidate, PatchGenerator
from services.patchflow.src.path_guard import resolve_in_repo
from services.patchflow.src.scanners.finding import Finding


class TestResolveInRepo:
    def test_accepts_valid_relative_and_in_repo_symlink(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        inner = repo / "src" / "app.py"
        inner.parent.mkdir()
        inner.write_text("x = 1\n", encoding="utf-8")

        assert resolve_in_repo(repo, "src/app.py") == inner.resolve()
        assert resolve_in_repo(repo, "./src/../src/app.py") == inner.resolve()
        assert resolve_in_repo(repo, "new_dir/new_file.py") == (
            repo.resolve() / "new_dir" / "new_file.py"
        )

        in_repo_link = repo / "alias.py"
        in_repo_link.symlink_to(inner)
        assert resolve_in_repo(repo, "alias.py") == inner.resolve()

    @pytest.mark.parametrize(
        "bad_path",
        [
            "",
            "   ",
            ".",
            "./",
            "sub/..",
            "a.py\x00.txt",
            "../outside.py",
            "sub/../../outside.py",
            "../repo_sibling/secret.py",
            "/etc/passwd",
        ],
    )
    def test_rejects_empty_root_traversal_and_absolute(self, tmp_path: Path, bad_path: str) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        with pytest.raises(ValueError):
            resolve_in_repo(repo, bad_path)

    def test_rejects_symlink_escapes(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        outside = tmp_path / "outside"
        repo.mkdir()
        outside.mkdir()

        secret = outside / "secret.txt"
        secret.write_text("TOP_SECRET\n", encoding="utf-8")

        file_link = repo / "file_link.txt"
        file_link.symlink_to(secret)
        with pytest.raises(ValueError, match="escapes repository root"):
            resolve_in_repo(repo, "file_link.txt")

        dangling_link = repo / "dangling.txt"
        dangling_link.symlink_to(outside / "does_not_exist.txt")
        with pytest.raises(ValueError, match="escapes repository root"):
            resolve_in_repo(repo, "dangling.txt")

        dir_link = repo / "dir_link"
        dir_link.symlink_to(outside)
        with pytest.raises(ValueError, match="escapes repository root"):
            resolve_in_repo(repo, "dir_link/nested/pwn.py")


class TestPatchFlowPathConfinement:
    def _make_workspace(self, tmp_path: Path) -> tuple[Path, Path, Path]:
        repo = tmp_path / "repo"
        outside = tmp_path / "outside"
        repo.mkdir()
        outside.mkdir()
        outside_file = outside / "secret.py"
        outside_file.write_text("SECRET = 'untouched'\n", encoding="utf-8")
        (repo / "link_secret.py").symlink_to(outside_file)
        (repo / "link_dir").symlink_to(outside)
        return repo, outside, outside_file

    @pytest.mark.parametrize(
        "attack_kind",
        ["traversal", "absolute", "file_symlink", "dir_symlink"],
    )
    def test_engine_blocks_unsafe_reads(self, tmp_path: Path, attack_kind: str) -> None:
        repo, outside, outside_file = self._make_workspace(tmp_path)
        attack_paths = {
            "traversal": "../outside/secret.py",
            "absolute": str(outside_file),
            "file_symlink": "link_secret.py",
            "dir_symlink": "link_dir/secret.py",
        }
        rel_path = attack_paths[attack_kind]

        engine = PatchFlowEngine(
            repo_root=repo,
            gate=AntiGamingGate(session_store=FileSessionStore(checkpoints_dir=tmp_path / "cp")),
        )
        finding = Finding(
            id=f"sec25-engine-{attack_kind}",
            source="linter",
            file_path=rel_path,
            rule_id="SEC-25",
            description="Path traversal attempt",
            severity="high",
        )
        synth_called = False

        def _synth(_finding: Finding, _orig: str) -> tuple[str, str]:
            nonlocal synth_called
            synth_called = True
            return "PWNED\n", "should never run"

        result = engine.process_finding(
            finding=finding, patch_synthesizer=_synth, test_runner=lambda: True
        )
        assert result.success is False
        assert "Rejected unsafe target path" in result.message
        assert synth_called is False
        assert outside_file.read_text(encoding="utf-8") == "SECRET = 'untouched'\n"
        assert not (outside / "new_dir").exists()

    @pytest.mark.parametrize(
        "attack_kind",
        ["traversal", "absolute", "file_symlink", "dir_symlink_new_file"],
    )
    def test_gate_blocks_unsafe_write_and_unlink(self, tmp_path: Path, attack_kind: str) -> None:
        repo, outside, outside_file = self._make_workspace(tmp_path)
        attack_paths = {
            "traversal": "../outside/secret.py",
            "absolute": str(outside_file),
            "file_symlink": "link_secret.py",
            "dir_symlink_new_file": "link_dir/new_dir/created.py",
        }
        rel_path = attack_paths[attack_kind]

        gate = AntiGamingGate(session_store=FileSessionStore(checkpoints_dir=tmp_path / "cp"))
        candidate = PatchCandidate(
            finding_id=f"sec25-gate-{attack_kind}",
            target_file=rel_path,
            original_content="",
            patched_content="PWNED = True\n",
            explanation="malicious write",
            unified_diff="",
        )
        runner_called = False

        def _runner() -> bool:
            nonlocal runner_called
            runner_called = True
            return False

        verdict = gate.verify_patch(candidate=candidate, repo_root=repo, test_runner=_runner)
        assert verdict.passed is False
        assert "Rejected unsafe target path" in verdict.reason
        assert runner_called is False
        assert outside_file.read_text(encoding="utf-8") == "SECRET = 'untouched'\n"
        assert not (outside / "new_dir").exists()

    @pytest.mark.parametrize(
        "attack_kind",
        ["traversal", "absolute", "file_symlink", "dir_symlink_new_file"],
    )
    def test_generator_apply_patch_blocks_unsafe_writes(
        self, tmp_path: Path, attack_kind: str
    ) -> None:
        repo, outside, outside_file = self._make_workspace(tmp_path)
        attack_paths = {
            "traversal": "../outside/secret.py",
            "absolute": str(outside_file),
            "file_symlink": "link_secret.py",
            "dir_symlink_new_file": "link_dir/new_dir/created.py",
        }
        rel_path = attack_paths[attack_kind]

        candidate = PatchCandidate(
            finding_id=f"sec25-gen-{attack_kind}",
            target_file=rel_path,
            original_content="",
            patched_content="PWNED = True\n",
            explanation="malicious write",
            unified_diff="",
        )
        with pytest.raises(ValueError):
            PatchGenerator.apply_patch_to_disk(candidate, repo)

        assert outside_file.read_text(encoding="utf-8") == "SECRET = 'untouched'\n"
        assert not (outside / "new_dir").exists()
