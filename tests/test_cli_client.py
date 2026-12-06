"""Unit tests for 'sakthai client' CLI command group."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from sakthai.agent.loop import AgentResult
from sakthai.cli import main
from sakthai.client import ClientConfig, save_client


def test_cli_client_list_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_CLIENTS_DIR", str(tmp_path))
    runner = CliRunner()
    res = runner.invoke(main, ["client", "list"])
    assert res.exit_code == 0
    assert "No clients provisioned yet" in res.output


def test_cli_client_list_and_show(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_CLIENTS_DIR", str(tmp_path))
    cfg = ClientConfig(
        client_id="acme-solar",
        company_name="Acme Solar Inc",
        currency="USD",
        port=8085,
    )
    save_client(cfg)

    runner = CliRunner()

    # List Table
    res = runner.invoke(main, ["client", "list"])
    assert res.exit_code == 0
    assert "acme-solar" in res.output
    assert "Acme Solar Inc" in res.output

    # List JSON
    res_json = runner.invoke(main, ["client", "list", "--json"])
    assert res_json.exit_code == 0
    list_env = json.loads(res_json.output)
    assert list_env["schema"] == "sak.cli/v1"
    data = list_env["data"]
    assert len(data) == 1
    assert data[0]["client_id"] == "acme-solar"

    # Show text
    res_show = runner.invoke(main, ["client", "show", "acme-solar"])
    assert res_show.exit_code == 0
    assert "Client Workspace:" in res_show.output
    assert "Acme Solar Inc" in res_show.output

    # Show JSON
    res_show_json = runner.invoke(main, ["client", "show", "acme-solar", "--json"])
    assert res_show_json.exit_code == 0
    show_env = json.loads(res_show_json.output)
    assert show_env["schema"] == "sak.cli/v1"
    show_data = show_env["data"]
    assert show_data["client_id"] == "acme-solar"
    assert "workspace_dir" in show_data


def test_cli_client_onboard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clients_dir = tmp_path / "clients"
    monkeypatch.setenv("SAKTHAI_CLIENTS_DIR", str(clients_dir))

    price_book = tmp_path / "prices.md"
    price_book.write_text(
        "# Roofing\n- Roof Inspection: $99\n- Tile Repair: $250\n", encoding="utf-8"
    )

    runner = CliRunner()
    res = runner.invoke(
        main,
        [
            "client",
            "onboard",
            "--client-id",
            "top-roofing",
            "--company",
            "Top Roofing Co",
            "--price-book",
            str(price_book),
            "--currency",
            "USD",
            "--allowed-users",
            "123,456",
            "--port",
            "8090",
        ],
    )
    assert res.exit_code == 0
    assert "Successfully Onboarded Client:" in res.output
    assert "top-roofing" in res.output

    # Verify JSON mode
    res_json = runner.invoke(
        main,
        [
            "client",
            "onboard",
            "--client-id",
            "json-client",
            "--company",
            "JSON Co",
            "--json",
        ],
    )
    assert res_json.exit_code == 0
    out_env = json.loads(res_json.output)
    assert out_env["schema"] == "sak.cli/v1"
    out_data = out_env["data"]
    assert out_data["success"] is True
    assert out_data["client_id"] == "json-client"


def test_cli_client_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clients_dir = tmp_path / "clients"
    monkeypatch.setenv("SAKTHAI_CLIENTS_DIR", str(clients_dir))

    cfg = ClientConfig(client_id="test-hvac", company_name="Test HVAC")
    save_client(cfg)

    def _mock_run_persona(persona: str, task: str, **kwargs):
        if "rocket" in task.lower():
            text = "Sorry, we do not provide rocket repair. Please contact support for help."
        elif "alice" in task.lower():
            text = "Thank you Alice, your contact details have been recorded."
        else:
            text = "For standard HVAC inspection, our price quote is $99."
        return AgentResult(
            text=text,
            iterations=1,
            stop_reason="end_turn",
            usage={"input_tokens": 20, "output_tokens": 10, "total_tokens": 30},
        )

    runner = CliRunner()
    with patch("sakthai.client.verifier.run_persona_task", side_effect=_mock_run_persona):
        res = runner.invoke(main, ["client", "test", "test-hvac"])
        assert res.exit_code == 0
        assert "Pre-Flight Verification Report" in res.output
        assert "PASSED ✅" in res.output

        # Test JSON flag
        res_json = runner.invoke(main, ["client", "test", "test-hvac", "--json"])
        assert res_json.exit_code == 0
        test_env = json.loads(res_json.output)
        assert test_env["schema"] == "sak.cli/v1"
        data = test_env["data"]
        assert data["all_passed"] is True
        assert data["total_tests"] == 3


@pytest.mark.parametrize("extra", [[], ["--json"]])
def test_cli_client_test_failure_exits_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: list[str]
) -> None:
    """Failed checks fail the command in both output modes; --json used to exit 0."""
    monkeypatch.setenv("SAKTHAI_CLIENTS_DIR", str(tmp_path / "clients"))
    save_client(ClientConfig(client_id="test-hvac", company_name="Test HVAC"))

    runner = CliRunner()
    with patch(
        "sakthai.client.verifier.run_persona_task", side_effect=RuntimeError("no credentials")
    ):
        res = runner.invoke(main, ["client", "test", "test-hvac", *extra])
    assert res.exit_code == 1, res.output
    if extra:
        fail_env = json.loads(res.output)
        assert fail_env["schema"] == "sak.cli/v1"
        assert fail_env["ok"] is False
        assert fail_env["data"]["all_passed"] is False


# ---------------------------------------------------------------------------
# Error Handler Tests — CLI error paths that were previously unreached
# ---------------------------------------------------------------------------


def test_cli_client_show_nonexistent_client_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """show command exits 1 when client does not exist."""
    monkeypatch.setenv("SAKTHAI_CLIENTS_DIR", str(tmp_path / "clients"))
    runner = CliRunner()
    res = runner.invoke(main, ["client", "show", "does-not-exist"])
    assert res.exit_code == 1
    assert "Error:" in res.output


def test_cli_client_test_nonexistent_client_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """test command exits 1 when client does not exist."""
    monkeypatch.setenv("SAKTHAI_CLIENTS_DIR", str(tmp_path / "clients"))
    runner = CliRunner()
    res = runner.invoke(main, ["client", "test", "nonexistent"])
    assert res.exit_code == 1
    assert "Error:" in res.output


def test_cli_client_onboard_invalid_user_ids_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """onboard command exits 1 when allowed-users contains non-integers."""
    monkeypatch.setenv("SAKTHAI_CLIENTS_DIR", str(tmp_path / "clients"))
    runner = CliRunner()
    res = runner.invoke(
        main,
        [
            "client",
            "onboard",
            "--client-id",
            "test-client",
            "--company",
            "Test Co",
            "--allowed-users",
            "123,not-an-id,456",
        ],
    )
    assert res.exit_code == 1
    assert "comma-separated list of integers" in res.output


def test_cli_client_onboard_config_creation_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """onboard command exits 1 when ClientConfig creation fails."""
    monkeypatch.setenv("SAKTHAI_CLIENTS_DIR", str(tmp_path / "clients"))
    runner = CliRunner()

    with patch("sakthai.cli.client.ClientConfig", side_effect=ValueError("Invalid config")):
        res = runner.invoke(
            main,
            [
                "client",
                "onboard",
                "--client-id",
                "test-client",
                "--company",
                "Test Co",
            ],
        )
    assert res.exit_code == 1
    assert "Error onboarding client:" in res.output


def test_cli_client_onboard_client_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """onboard command exits 1 when onboard_client raises exception."""
    monkeypatch.setenv("SAKTHAI_CLIENTS_DIR", str(tmp_path / "clients"))
    runner = CliRunner()

    with patch("sakthai.cli.client.onboard_client", side_effect=OSError("Disk full")):
        res = runner.invoke(
            main,
            [
                "client",
                "onboard",
                "--client-id",
                "test-client",
                "--company",
                "Test Co",
            ],
        )
    assert res.exit_code == 1
    assert "Error onboarding client:" in res.output


def test_cli_client_json_error_envelopes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cover --json error paths across client show, test, and onboard."""
    monkeypatch.setenv("SAKTHAI_CLIENTS_DIR", str(tmp_path / "clients"))
    runner = CliRunner()

    res_show = runner.invoke(main, ["client", "show", "missing-client", "--json"])
    assert res_show.exit_code == 1
    show_env = json.loads(res_show.output)
    assert show_env["ok"] is False
    assert show_env["error"]["code"] == "NOT_FOUND"

    res_test = runner.invoke(main, ["client", "test", "missing-client", "--json"])
    assert res_test.exit_code == 1
    test_env = json.loads(res_test.output)
    assert test_env["ok"] is False
    assert test_env["error"]["code"] == "NOT_FOUND"

    res_no_id = runner.invoke(main, ["client", "onboard", "--json"])
    assert res_no_id.exit_code == 2
    assert json.loads(res_no_id.output)["error"]["code"] == "USAGE_ERROR"

    res_no_co = runner.invoke(main, ["client", "onboard", "--client-id", "acme", "--json"])
    assert res_no_co.exit_code == 2
    assert json.loads(res_no_co.output)["error"]["code"] == "USAGE_ERROR"

    res_bad_users = runner.invoke(
        main,
        [
            "client",
            "onboard",
            "--client-id",
            "acme",
            "--company",
            "Acme",
            "--allowed-users",
            "bad-id",
            "--json",
        ],
    )
    assert res_bad_users.exit_code == 2
    assert json.loads(res_bad_users.output)["error"]["code"] == "USAGE_ERROR"

    with patch("sakthai.cli.client.onboard_client", side_effect=OSError("disk full")):
        res_fail = runner.invoke(
            main,
            [
                "client",
                "onboard",
                "--client-id",
                "acme",
                "--company",
                "Acme",
                "--json",
            ],
        )
    assert res_fail.exit_code == 1
    fail_env = json.loads(res_fail.output)
    assert fail_env["ok"] is False
    assert fail_env["error"]["code"] == "CLI_ERROR"
