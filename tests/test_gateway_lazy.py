"""``sakthai.gateway`` and ``sak gateway`` load the router only when they need it.

Importing the package used to import the router, the MCP SDK and the Antigravity
SDK, which made ``sak gateway --help`` and ``sak gateway <TAB>`` take over a second.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

import sakthai.cli.gateway as cli_gateway
import sakthai.gateway as gateway
from sakthai.gateway.server import RuntimeGatewayServer

_HEAVY = (
    "anthropic",
    "google.antigravity",
    "google.genai",
    "httpx",
    "mcp",
    "sakthai.agent_platform",
    "sakthai.gateway.router",
    "sakthai.gateway.server",
    "sakthai.mcp",
    "sakthai.web.server",
)


def _loaded(code: str, **env: str) -> list[str]:
    """Which of `_HEAVY` are loaded after CODE runs in a new interpreter."""
    script = (
        f"import json, sys\ntry:\n    {code}\nexcept SystemExit:\n    pass\n"
        f"print('\\n' + json.dumps([m for m in {_HEAVY!r} if m in sys.modules]))"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=True,
    )
    loaded: list[str] = json.loads(result.stdout.splitlines()[-1])
    return loaded


@pytest.mark.parametrize("argv", [["gateway", "--help"], ["gateway", "status", "--help"]])
def test_gateway_help_loads_no_server_or_sdk(argv: list[str]) -> None:
    code = f"from sakthai.cli import main; main({argv!r}, prog_name='sak')"
    assert _loaded(code) == []


def test_gateway_completion_loads_no_server_or_sdk() -> None:
    code = "from sakthai.cli import main; main([], prog_name='sak')"
    env = {"_SAK_COMPLETE": "bash_complete", "COMP_WORDS": "sak gateway ", "COMP_CWORD": "2"}
    assert _loaded(code, **env) == []


def test_gateway_config_loads_no_server_or_sdk() -> None:
    assert _loaded("import sakthai.gateway.config") == []


def test_every_export_resolves() -> None:
    assert set(gateway._EXPORTS) | {"create_gateway_server"} == set(gateway.__all__)
    for name in gateway.__all__:
        assert getattr(gateway, name) is not None
    assert gateway.RuntimeGatewayServer is RuntimeGatewayServer
    assert set(gateway.__all__) <= set(dir(gateway))


def test_create_gateway_server_builds_the_configured_server() -> None:
    server = gateway.create_gateway_server(port=0, bearer_token="test-token-value")
    assert isinstance(server, RuntimeGatewayServer)
    assert server.config.bearer_token == "test-token-value"


def test_cli_module_still_exposes_the_server_class() -> None:
    assert cli_gateway.RuntimeGatewayServer is RuntimeGatewayServer


@pytest.mark.parametrize("module", [gateway, cli_gateway])
def test_unknown_attribute_raises(module: object) -> None:
    with pytest.raises(AttributeError, match="no_such_name"):
        module.no_such_name  # type: ignore[attr-defined]  # noqa: B018
