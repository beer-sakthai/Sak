"""uv rejects ``--all-extras`` together with ``--extra`` on the same command.

``weekly-mutation.yml`` ran ``uv sync --locked --all-extras --dev --extra
mutation``, which exits 2 with "the argument '--all-extras' cannot be used
with '--extra <EXTRA>'". The workflow only runs weekly, so both of its runs
failed at install and mutation testing never ran. This guard runs on every PR.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"

_UV_COMMAND = re.compile(r"\buv\s+(?:sync|run|export|lock)\b[^\n]*")


def test_no_uv_command_combines_all_extras_with_extra() -> None:
    offenders = []
    for path in sorted(WORKFLOWS_DIR.glob("*.y*ml")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for match in _UV_COMMAND.finditer(line):
                command = match.group(0)
                if "--all-extras" in command and re.search(r"--extra[\s=]", command):
                    offenders.append(f"{path.name}:{lineno}: {command.strip()}")
    assert not offenders, "uv rejects --all-extras with --extra:\n" + "\n".join(offenders)
