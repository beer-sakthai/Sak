from unittest.mock import MagicMock, patch

import pytest
from teams_copilot_mcp import catalog, server


def test_resolve_path_fills_placeholders():
    result = server._resolve_path(
        "/teams/{team_id}/channels/{channel_id}", {"team_id": "T1", "channel_id": "C1"}
    )
    assert result == "/teams/T1/channels/C1"


def test_resolve_path_raises_on_missing_param():
    with pytest.raises(ValueError, match="channel_id"):
        server._resolve_path("/teams/{team_id}/channels/{channel_id}", {"team_id": "T1"})


def test_execute_action_raises_on_unknown_id():
    with pytest.raises(ValueError, match="does_not_exist"):
        server.execute_action(action_id="does_not_exist")


def test_execute_action_unknown_id_suggests_close_ids():
    with pytest.raises(ValueError, match="Did you mean:.*list_channels"):
        server.execute_action(action_id="list_channel")


def test_execute_action_gates_delegated_auth_actions():
    with pytest.raises(NotImplementedError, match="delegated"):
        server.execute_action(action_id="copilot_retrieval_query")


def test_execute_action_dispatches_to_graph_client():
    fake_client = MagicMock()
    fake_client.request.return_value = {"id": "chan-1"}

    with patch("teams_copilot_mcp.server.get_client", return_value=fake_client):
        result = server.execute_action(
            action_id="list_channels",
            path_params={"team_id": "T1"},
        )

    fake_client.request.assert_called_once_with(
        "GET", "/teams/T1/channels", params=None, json_body=None
    )
    assert result == {"id": "chan-1"}


def test_resolve_path_encodes_params_so_they_stay_one_segment():
    result = server._resolve_path(
        "/teams/{team_id}/channels/{channel_id}",
        {"team_id": "T1/members?x=#", "channel_id": "19:abc@thread.tacv2"},
    )
    assert result == "/teams/T1%2Fmembers%3Fx%3D%23/channels/19:abc@thread.tacv2"


def test_execute_raw_refuses_writes_by_default(monkeypatch):
    monkeypatch.delenv("TEAMS_MCP_RAW_WRITE", raising=False)
    fake_client = MagicMock()
    with patch("teams_copilot_mcp.server.get_client", return_value=fake_client):
        with pytest.raises(PermissionError, match="TEAMS_MCP_RAW_WRITE"):
            server.execute_raw(method="DELETE", path="/users/U1")
        server.execute_raw(method="get", path="/users/U1")
    fake_client.request.assert_called_once_with("get", "/users/U1", params=None, json_body=None)


def test_execute_raw_passes_through_to_graph_client(monkeypatch):
    monkeypatch.setenv("TEAMS_MCP_RAW_WRITE", "1")
    fake_client = MagicMock()
    fake_client.request.return_value = {"ok": True}

    with patch("teams_copilot_mcp.server.get_client", return_value=fake_client):
        result = server.execute_raw(
            method="POST", path="/custom/path", query_params={"$top": 5}, body={"a": 1}
        )

    fake_client.request.assert_called_once_with(
        "POST", "/custom/path", params={"$top": 5}, json_body={"a": 1}
    )
    assert result == {"ok": True}


@pytest.fixture
def writes_allowed(monkeypatch):
    monkeypatch.setenv("TEAMS_MCP_WRITE", "1")


@pytest.mark.parametrize("value", [None, "", "0"])
def test_writes_are_refused_by_default(monkeypatch, value):
    monkeypatch.delenv("TEAMS_MCP_WRITE", raising=False)
    if value is not None:
        monkeypatch.setenv("TEAMS_MCP_WRITE", value)
    fake_client = MagicMock()
    writes = [s for s in catalog.CATALOG if s.method != "GET" and not s.requires_delegated_auth]
    assert writes
    with patch("teams_copilot_mcp.server.get_client", return_value=fake_client):
        for spec in writes:
            with pytest.raises(PermissionError, match="TEAMS_MCP_WRITE"):
                server.execute_action(
                    action_id=spec.id, path_params=dict.fromkeys(spec.params, "x")
                )
        with pytest.raises(PermissionError, match="TEAMS_MCP_WRITE"):
            server.send_channel_message(team_id="T1", channel_id="C1", content="hello")
    fake_client.request.assert_not_called()


def test_execute_action_writes_when_the_operator_opts_in(writes_allowed):
    fake_client = MagicMock()
    with patch("teams_copilot_mcp.server.get_client", return_value=fake_client):
        server.execute_action(
            action_id="create_calendar_event", path_params={"user_id": "U1"}, body={"subject": "s"}
        )
    fake_client.request.assert_called_once_with(
        "POST", "/users/U1/calendar/events", params=None, json_body={"subject": "s"}
    )


def test_send_channel_message_builds_body(writes_allowed):
    fake_client = MagicMock()
    fake_client.request.return_value = {}

    with patch("teams_copilot_mcp.server.get_client", return_value=fake_client):
        server.send_channel_message(team_id="T1", channel_id="C1", content="hello")

    fake_client.request.assert_called_once_with(
        "POST",
        "/teams/T1/channels/C1/messages",
        json_body={"body": {"content": "hello"}},
    )


def test_list_calendar_events_builds_query_params():
    fake_client = MagicMock()
    fake_client.request.return_value = {"value": []}

    with patch("teams_copilot_mcp.server.get_client", return_value=fake_client):
        server.list_calendar_events(user_id="u1", top=10)

    fake_client.request.assert_called_once_with(
        "GET",
        "/users/u1/calendar/events",
        params={"$top": 10, "$orderby": "start/dateTime"},
    )


def test_copilot_retrieval_query_tool_never_calls_graph_client():
    fake_client = MagicMock()

    with (
        patch("teams_copilot_mcp.server.get_client", return_value=fake_client),
        pytest.raises(NotImplementedError),
    ):
        server.copilot_retrieval_query(query_text="find docs", data_source="sharePoint")

    assert fake_client.request.call_count == 0


def test_search_actions_result_includes_delegated_auth_flag():
    results = server.search_actions("copilot")
    entry = next(r for r in results if r["id"] == "copilot_retrieval_query")
    assert entry["requires_delegated_auth"] is True


def test_list_channels_calls_graph_client():
    fake_client = MagicMock()
    fake_client.request.return_value = {"value": []}

    with patch("teams_copilot_mcp.server.get_client", return_value=fake_client):
        server.list_channels(team_id="T1")

    fake_client.request.assert_called_once_with("GET", "/teams/T1/channels")


def test_get_meeting_transcript_calls_graph_client():
    fake_client = MagicMock()
    fake_client.request.return_value = "WEBVTT\n..."

    with patch("teams_copilot_mcp.server.get_client", return_value=fake_client):
        result = server.get_meeting_transcript(user_id="u1", meeting_id="m1", transcript_id="t1")

    fake_client.request.assert_called_once_with(
        "GET", "/users/u1/onlineMeetings/m1/transcripts/t1/content"
    )
    assert result == "WEBVTT\n..."


def test_convenience_tools_reject_control_characters():
    with pytest.raises(ValueError, match="ASCII control characters are not allowed"):
        server.list_channels(team_id="T1\n")

    with pytest.raises(ValueError, match="ASCII control characters are not allowed"):
        server.send_channel_message(team_id="T1", channel_id="C1\x00", content="hello")

    with pytest.raises(ValueError, match="ASCII control characters are not allowed"):
        server.list_calendar_events(user_id="u1\r", top=10)

    with pytest.raises(ValueError, match="ASCII control characters are not allowed"):
        server.get_meeting_transcript(user_id="u1", meeting_id="m1", transcript_id="t1\t")


def _run_check(granted):
    fake_client = MagicMock()
    fake_client.granted_permissions.return_value = granted
    with (
        patch("teams_copilot_mcp.server.get_client", return_value=fake_client),
        patch("sys.argv", ["teams-copilot-mcp", "--check-permissions"]),
        patch.object(server.mcp, "run") as run,
        pytest.raises(SystemExit) as exc_info,
    ):
        server.main()
    run.assert_not_called()
    return exc_info.value.code


def test_check_permissions_flags_a_grant_no_action_needs(capsys):
    assert _run_check({"Team.ReadBasic.All", "Mail.ReadWrite"}) == 1
    out = capsys.readouterr().out
    assert "Team.ReadBasic.All: list_teams_in_org" in out
    assert "Mail.ReadWrite: NOT NEEDED" in out


def test_check_permissions_passes_when_every_grant_is_used(capsys):
    assert _run_check({"Team.ReadBasic.All"}) == 0
    assert "NOT NEEDED" not in capsys.readouterr().out


def test_main_serves_without_the_flag():
    with (
        patch("sys.argv", ["teams-copilot-mcp"]),
        patch.object(server.mcp, "run") as run,
    ):
        server.main()
    run.assert_called_once_with()
