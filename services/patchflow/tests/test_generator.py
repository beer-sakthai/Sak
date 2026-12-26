"""Tests for PatchFlow generator and unified diff creation."""

from __future__ import annotations

from services.patchflow.src.generator import PatchGenerator
from services.patchflow.src.scanners.finding import Finding


class TestPatchGenerator:
    def test_generate_diff(self):
        orig = "def hello():\n    return 'world'\n"
        patched = "def hello():\n    return 'sakthai'\n"
        diff = PatchGenerator.generate_diff(orig, patched, "hello.py")
        assert "--- a/hello.py" in diff
        assert "+++ b/hello.py" in diff
        assert "-    return 'world'" in diff
        assert "+    return 'sakthai'" in diff

    def test_create_candidate(self):
        finding = Finding(
            id="f-1",
            source="linter",
            file_path="src/main.py",
            rule_id="F401",
        )
        orig = "import os\nimport sys\n"
        patched = "import sys\n"
        cand = PatchGenerator.create_candidate(
            finding=finding,
            original_content=orig,
            patched_content=patched,
            explanation="Remove unused os import",
        )
        assert cand.finding_id == "f-1"
        assert cand.target_file == "src/main.py"
        assert "-import os" in cand.unified_diff
        assert cand.explanation == "Remove unused os import"

    def test_apply_patch_to_disk_logs_warning_on_oserror(self, tmp_path, caplog, monkeypatch):
        from pathlib import Path

        from services.patchflow.src.generator import PatchCandidate

        cand = PatchCandidate(
            finding_id="f-oserr",
            target_file="src/main.py",
            original_content="x = 1\n",
            patched_content="x = 2\n",
            explanation="update",
            unified_diff="",
        )

        def _raise_oserror(self, *args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(Path, "write_text", _raise_oserror)

        with caplog.at_level("WARNING", logger="services.patchflow.src.generator"):
            result = PatchGenerator.apply_patch_to_disk(cand, tmp_path)

        assert result is False
        assert any(
            "Failed to apply patch to src/main.py" in rec.message and "disk full" in rec.message
            for rec in caplog.records
        )
