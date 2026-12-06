"""Coverage tests for agent_workflow.cli error, inspect, list, and parser edge branches."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_workflow.cli import cli_main, main
from agent_workflow.models import RunHistory, RunStatus, StepResult
from agent_workflow.persistence import RunHistoryStore


class TestWorkflowCLICoverage(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_dir.name)
        self._old_storage = os.environ.get("AGENT_WORKFLOW_STORAGE_DIR")
        os.environ["AGENT_WORKFLOW_STORAGE_DIR"] = self.temp_dir.name

    def tearDown(self) -> None:
        if self._old_storage is None:
            os.environ.pop("AGENT_WORKFLOW_STORAGE_DIR", None)
        else:
            os.environ["AGENT_WORKFLOW_STORAGE_DIR"] = self._old_storage
        self.temp_dir.cleanup()

    def test_help_and_missing_files_exit_codes(self) -> None:
        self.assertEqual(main([]), 0)
        missing = str(self.base / "missing.yaml")
        self.assertEqual(cli_main(["validate", missing]), 2)
        self.assertEqual(cli_main(["run", missing]), 2)

        bad_yaml = self.base / "bad.yaml"
        bad_yaml.write_text("name: bad\nsteps: [\n", encoding="utf-8")
        self.assertEqual(cli_main(["validate", str(bad_yaml)]), 2)

        cyclic = self.base / "cyclic.yaml"
        cyclic.write_text(
            "name: c\nsteps:\n  - id: a\n    depends_on: [b]\n  - id: b\n    depends_on: [a]\n",
            encoding="utf-8",
        )
        self.assertEqual(cli_main(["run", str(cyclic)]), 2)

    def test_run_failed_workflow_returns_exit_1(self) -> None:
        failing = self.base / "fail.yaml"
        failing.write_text(
            "name: fail_wf\nsteps:\n  - id: bad\n    action: python\n    params:\n      expr: \"__import__('os')\"\n",
            encoding="utf-8",
        )
        self.assertEqual(cli_main(["run", str(failing), "--run-id", "fail-run"]), 1)

    def test_inspect_step_missing_and_empty_list(self) -> None:
        self.assertEqual(cli_main(["--storage-dir", self.temp_dir.name, "list"]), 0)
        self.assertEqual(cli_main(["--storage-dir", self.temp_dir.name, "inspect", "missing"]), 1)

        store = RunHistoryStore(storage_dir=self.temp_dir.name)
        history = RunHistory(
            run_id="r-step",
            workflow_name="wf",
            status=RunStatus.COMPLETED,
            start_time="2026-01-01T00:00:00Z",
            step_results={
                "s1": StepResult(step_id="s1", status=RunStatus.COMPLETED, attempts=1, output="ok")
            },
        )
        store.save_run_history(history)

        self.assertEqual(
            cli_main(["--storage-dir", self.temp_dir.name, "inspect", "r-step", "--step", "s1"]),
            0,
        )
        self.assertEqual(
            cli_main(["--storage-dir", self.temp_dir.name, "inspect", "r-step", "--step", "nope"]),
            1,
        )

    def test_list_and_inspect_generic_exception_return_1(self) -> None:
        with patch.object(RunHistoryStore, "list_runs", side_effect=OSError("disk")):
            self.assertEqual(cli_main(["--storage-dir", self.temp_dir.name, "list"]), 1)
        with patch.object(RunHistoryStore, "load_run_history", side_effect=OSError("disk")):
            self.assertEqual(
                cli_main(["--storage-dir", self.temp_dir.name, "inspect", "any-run"]), 1
            )
