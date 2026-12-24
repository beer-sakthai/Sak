"""Step outputs reach a command as data: never as extra arguments, a program or code."""

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from agent_workflow.executor import WorkflowExecutor
from agent_workflow.models import StepDefinition, WorkflowDefinition

SHOW_ARGS = f"{sys.executable} -c 'import json,sys; print(json.dumps(sys.argv[1:]))'"


class TestShellArguments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_steps(self, command, text="", timeout=None):
        steps = [
            StepDefinition(id="fetch", action="echo", params={"text": text}),
            StepDefinition(
                id="use",
                action="shell",
                params={"cmd": command},
                depends_on=["fetch"],
                timeout=timeout,
            ),
        ]
        workflow = WorkflowDefinition(name="wf", steps=steps)
        history = asyncio.run(WorkflowExecutor(Path(self.tmp.name)).execute_workflow(workflow))
        return history.step_results["use"]

    def args(self, template, text):
        result = self.run_steps(f"{SHOW_ARGS} {template}", text)
        self.assertIsNone(result.error)
        return json.loads(result.output["stdout"])

    def test_output_stays_one_argument(self):
        for text in ("x --output=pwned.txt", "it's; rm -rf / \"q", "", "a\nb"):
            for template in (
                "${steps.fetch.output.text}",
                "${ steps.fetch.output.text }",
                "'${steps.fetch.output.text}'",
            ):
                with self.subTest(text=text, template=template):
                    self.assertEqual(self.args(template, text), [text])

    def test_output_inside_an_argument(self):
        self.assertEqual(self.args("--q=${steps.fetch.output.text} z", "a b"), ["--q=a b", "z"])

    def test_non_text_output_becomes_text(self):
        self.assertEqual(self.args("${steps.fetch.output.text}", 7), ["7"])

    def test_output_cannot_choose_the_program(self):
        result = self.run_steps("${steps.fetch.output.text}", "id")
        self.assertIn("cannot choose the program", result.error)

    def test_output_cannot_be_inline_code(self):
        for command in (
            'bash -c "echo ${steps.fetch.output.text}"',
            '/bin/sh -ec "echo ${steps.fetch.output.text}"',
            'env python3 -c "print(${steps.fetch.output.text})"',
            "python3 -c${steps.fetch.output.text}",
            'bash -c -- "echo ${steps.fetch.output.text}"',
            'bash -c -x "echo ${steps.fetch.output.text}"',
            'bash -cx "echo ${steps.fetch.output.text}"',
            'bash -o errexit -c "echo ${steps.fetch.output.text}"',
            'xargs sh -c "${steps.fetch.output.text}"',
            'fish -c "${steps.fetch.output.text}"',
            'pwsh -Command "${steps.fetch.output.text}"',
            'node --eval="${steps.fetch.output.text}"',
            'perl -ne "${steps.fetch.output.text}"',
            "env -S 'echo ${steps.fetch.output.text}'",
            "awk '${steps.fetch.output.text}' file",
            "ssh host 'ls ${steps.fetch.output.text}'",
            "bash ${steps.fetch.output.text}",
            "env bash ${steps.fetch.output.text}",
            "sudo awk '${steps.fetch.output.text}' file",
        ):
            with self.subTest(command=command):
                result = self.run_steps(command, "1")
                self.assertIn("cannot be part of inline code", result.error or "")

    def test_output_can_be_an_argument_to_inline_code(self):
        command = "bash -c 'echo \"$1\"' _ '${steps.fetch.output.text}'"
        result = self.run_steps(command, "$(id) a")
        self.assertEqual(result.output["stdout"].strip(), "$(id) a")

    def test_ordinary_options_still_take_an_output(self):
        for command in (
            "echo bash ${steps.fetch.output.text}",
            "printf %s -c ${steps.fetch.output.text}",
            "bash -e /dev/null ${steps.fetch.output.text}",
            "python3 -m json.tool --help ${steps.fetch.output.text}",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.run_steps(command, "a b").error)

    def test_template_in_an_output_does_not_read_another_step(self):
        """A step prints text that names a third step's output; the text stays as it is."""
        template = "$" + "{steps.private.output.k}"
        steps = [
            StepDefinition(id="private", action="echo", params={"k": "PRIVATE"}),
            StepDefinition(
                id="fetch",
                action="shell",
                params={"cmd": "printf '$%s' '{steps.private.output.k}'"},
                depends_on=["private"],
            ),
            StepDefinition(
                id="use",
                action="echo",
                params={"b": "got ${steps.fetch.output.stdout}"},
                depends_on=["fetch"],
            ),
        ]
        workflow = WorkflowDefinition(name="wf", steps=steps)
        history = asyncio.run(WorkflowExecutor(Path(self.tmp.name)).execute_workflow(workflow))
        self.assertEqual(history.step_results["use"].output["b"], f"got {template}")

    def test_timeout_also_kills_what_the_command_started(self):
        pid_file = Path(self.tmp.name) / "grandchild"
        started = time.monotonic()
        result = self.run_steps(f"bash -c 'sleep 30 & echo $! > {pid_file}; wait'", timeout=2)
        self.assertIsNotNone(result.error)
        self.assertLess(time.monotonic() - started, 15)  # did not wait for `sleep 30`
        pid = int(pid_file.read_text())
        for _ in range(50):
            try:
                state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            except OSError:
                return
            if state == "Z":
                return
            time.sleep(0.05)
        self.fail(f"process {pid} is still running")

    def test_timed_out_command_is_killed(self):
        pid_file = Path(self.tmp.name) / "pid"
        code = f'import os,time; open("{pid_file}","w").write(str(os.getpid())); time.sleep(30)'
        result = self.run_steps(f"{sys.executable} -c '{code}'", timeout=2)
        self.assertIsNotNone(result.error)
        pid = int(pid_file.read_text())
        time.sleep(0.1)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)


if __name__ == "__main__":
    unittest.main()
