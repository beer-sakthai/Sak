"""Tests for Hugging Face Hub Webhook ingestion, security verification, and handlers."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from sakthai.gateway.config import GatewayConfig
from sakthai.gateway.router import GatewayRouter
from sakthai.gateway.server import RuntimeGatewayServer
from sakthai.gateway.webhooks import (
    WebhookPayload,
    WebhookPayloadComment,
    WebhookPayloadDiscussion,
    WebhookPayloadEvent,
    WebhookPayloadRepo,
    WebhookPayloadUpdatedFile,
    dispatch_webhook_event,
    handle_auto_retrain,
    handle_bucket_job,
    handle_discussion_bot,
    handle_metadata_review,
    process_webhook_request,
    verify_webhook_secret,
)


def _make_payload(
    action: str = "update",
    scope: str = "repo.content",
    repo_name: str = "beer-sakthai/test-dataset",
    repo_type: str = "dataset",
    head_sha: str = "abc1234567890",
    discussion_num: int | None = None,
    comment_content: str | None = None,
    comment_author_id: str | None = "user-123",
    updated_files: list[dict[str, Any]] | None = None,
) -> WebhookPayload:
    disc = (
        WebhookPayloadDiscussion(num=discussion_num, title="Test PR", isPullRequest=True)
        if discussion_num is not None
        else None
    )
    comment = (
        WebhookPayloadComment(
            id="comm-1",
            content=comment_content,
            author={"id": comment_author_id} if comment_author_id else None,
        )
        if comment_content is not None
        else None
    )
    files = (
        [WebhookPayloadUpdatedFile(**f) for f in updated_files]
        if updated_files is not None
        else None
    )

    return WebhookPayload(
        event=WebhookPayloadEvent(action=action, scope=scope),
        repo=WebhookPayloadRepo(
            type=repo_type,
            name=repo_name,
            headSha=head_sha,
        ),
        discussion=disc,
        comment=comment,
        updatedFiles=files,
    )


# ---------------------------------------------------------------------------
# 1. Secret Verification
# ---------------------------------------------------------------------------


def test_verify_webhook_secret() -> None:
    expected = "super-secret-token-123"
    assert verify_webhook_secret(expected, expected) is True
    assert verify_webhook_secret("wrong-token", expected) is False
    assert verify_webhook_secret(None, expected) is False
    assert verify_webhook_secret(expected, None) is False
    assert verify_webhook_secret("", expected) is False
    assert verify_webhook_secret(expected, "") is False


# ---------------------------------------------------------------------------
# 2. Auto-Retrain Handler
# ---------------------------------------------------------------------------


def test_auto_retrain_valid_dataset_update() -> None:
    payload = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="beer-sakthai/speech-commands",
        repo_type="dataset",
        head_sha="commit-999",
    )
    result = handle_auto_retrain(payload, target_dataset="beer-sakthai/speech-commands")
    assert result["processed"] is False
    assert result["head_sha"] == "commit-999"
    assert result["status"] == "not_implemented"


def test_auto_retrain_ignores_non_dataset() -> None:
    payload = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="beer-sakthai/speech-model",
        repo_type="model",
    )
    result = handle_auto_retrain(payload)
    assert result["processed"] is False
    assert "not a dataset content update" in result["reason"]


def test_auto_retrain_ignores_mismatched_target() -> None:
    payload = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="other-user/dataset",
        repo_type="dataset",
    )
    result = handle_auto_retrain(payload, target_dataset="beer-sakthai/speech-commands")
    assert result["processed"] is False
    assert "does not match target" in result["reason"]


# ---------------------------------------------------------------------------
# 3. Discussion Bot Handler
# ---------------------------------------------------------------------------


def test_discussion_bot_mentions() -> None:
    payload = _make_payload(
        action="create",
        scope="discussion.comment",
        repo_name="beer-sakthai/my-model",
        repo_type="model",
        discussion_num=42,
        comment_content="Hey @sakthai_agent_bot can you review this model card?",
        comment_author_id="community-user",
    )
    result = handle_discussion_bot(payload, bot_username="@sakthai_agent_bot")
    assert result["processed"] is False
    assert result["discussion_num"] == 42
    assert result["status"] == "not_implemented"
    assert "reply" not in result


def test_discussion_bot_loop_prevention() -> None:
    payload = _make_payload(
        action="create",
        scope="discussion.comment",
        repo_name="beer-sakthai/my-model",
        repo_type="model",
        discussion_num=42,
        comment_content="Automated reply from @sakthai_agent_bot",
        comment_author_id="bot-user-id",
    )
    result = handle_discussion_bot(
        payload,
        bot_username="@sakthai_agent_bot",
        bot_author_id="bot-user-id",
    )
    assert result["processed"] is False
    assert "Self-authored comment ignored" in result["reason"]


def test_discussion_bot_ignores_unmentioned_comment() -> None:
    payload = _make_payload(
        action="create",
        scope="discussion.comment",
        repo_name="beer-sakthai/my-model",
        repo_type="model",
        discussion_num=42,
        comment_content="Just discussing between humans.",
        comment_author_id="human-user",
    )
    result = handle_discussion_bot(payload, bot_username="@sakthai_agent_bot")
    assert result["processed"] is False
    assert "not mentioned" in result["reason"]


def test_discussion_bot_scope_or_action_check() -> None:
    payload = _make_payload(
        action="delete",
        scope="discussion.comment",
        repo_name="beer-sakthai/my-model",
        repo_type="model",
    )
    result = handle_discussion_bot(payload)
    assert result["processed"] is False

    payload_wrong_scope = _make_payload(
        action="create",
        scope="repo",
        repo_name="beer-sakthai/my-model",
        repo_type="model",
    )
    result_wrong = handle_discussion_bot(payload_wrong_scope)
    assert result_wrong["processed"] is False


# ---------------------------------------------------------------------------
# 4. Metadata Review Handler
# ---------------------------------------------------------------------------


def test_metadata_review_approved() -> None:
    payload = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="beer-sakthai/good-model",
        repo_type="model",
    )
    card_data = {
        "license": "mit",
        "language": "th",
        "tags": ["nlp", "thai"],
        "description": "High quality model card",
    }
    result = handle_metadata_review(payload, repo_card_data=card_data)
    assert result["processed"] is True
    assert result["status"] == "approved"
    assert "Approved" in result["report"]


def test_metadata_review_changes_requested() -> None:
    payload = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="beer-sakthai/empty-card-model",
        repo_type="model",
    )
    card_data: dict[str, Any] = {}
    result = handle_metadata_review(payload, repo_card_data=card_data)
    assert result["processed"] is True
    assert result["status"] == "changes_requested"
    assert "Action Required" in result["report"]


def test_metadata_review_warning() -> None:
    payload = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="beer-sakthai/partial-card-model",
        repo_type="model",
    )
    card_data = {
        "license": "apache-2.0",
        "language": "en",
    }
    result = handle_metadata_review(payload, repo_card_data=card_data)
    assert result["processed"] is True
    assert result["status"] == "warning"


def test_metadata_review_ignores_other_types() -> None:
    payload = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="beer-sakthai/test-space",
        repo_type="space",
    )
    result = handle_metadata_review(payload)
    assert result["processed"] is False


# ---------------------------------------------------------------------------
# 5. Bucket Jobs Handler
# ---------------------------------------------------------------------------


def test_bucket_job_counts_files_but_claims_no_dispatch() -> None:
    payload = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="beer-sakthai/raw-data-bucket",
        repo_type="bucket",
        updated_files=[
            {"path": "data/sample.csv", "action": "add", "size": 1024},
            {"path": "logs/export.json", "action": "add", "size": 2048},
            {"path": "README.md", "action": "add", "size": 100},
        ],
    )
    result = handle_bucket_job(payload)
    assert result["processed"] is False
    assert result["total_files"] == 3
    assert result["transformable_count"] == 2
    assert result["status"] == "not_implemented"


def test_bucket_job_no_op_when_not_bucket() -> None:
    payload = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="beer-sakthai/my-model",
        repo_type="model",
    )
    result = handle_bucket_job(payload)
    assert result["processed"] is False


# ---------------------------------------------------------------------------
# 6. Master Dispatcher & Request Processor
# ---------------------------------------------------------------------------


def test_process_webhook_request_unauthorized() -> None:
    code, res = process_webhook_request(
        headers={},
        body={},
        expected_secret="expected-secret",
    )
    assert code == 401
    assert res["ok"] is False


@pytest.mark.parametrize(
    ("env", "accepted"),
    [
        ({"HF_WEBHOOK_SECRET": "hf-secret"}, "hf-secret"),
        ({"WEBHOOK_SECRET": "generic-secret"}, "generic-secret"),
        ({"HF_WEBHOOK_SECRET": "hf-secret", "WEBHOOK_SECRET": "generic-secret"}, "hf-secret"),
        ({}, None),
    ],
)
def test_process_webhook_request_reads_secret_from_env(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], accepted: str | None
) -> None:
    for name in ("HF_WEBHOOK_SECRET", "WEBHOOK_SECRET"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    for sent in ("hf-secret", "generic-secret"):
        # An authenticated request gets as far as the 400 for its invalid payload.
        code, _ = process_webhook_request(headers={"X-Webhook-Secret": sent}, body={"bad": 1})
        assert code == (400 if sent == accepted else 401)


def test_process_webhook_request_malformed_body() -> None:
    code, res = process_webhook_request(
        headers={"x-webhook-secret": "test-sec"},
        body={"invalid": "payload"},
        expected_secret="test-sec",
    )
    assert code == 400
    assert "Invalid webhook payload" in res["error"]


def test_process_webhook_request_success() -> None:
    payload_dict = {
        "event": {"action": "update", "scope": "repo.content"},
        "repo": {"type": "dataset", "name": "beer-sakthai/voice-data", "headSha": "sha123"},
    }
    code, res = process_webhook_request(
        headers={"X-Webhook-Secret": "test-sec"},
        body=payload_dict,
        expected_secret="test-sec",
    )
    assert code == 200
    assert res["ok"] is True
    assert res["summary"]["processed"] is True
    assert "auto_retrain" in res["summary"]["handlers"]


def test_dispatch_webhook_event() -> None:
    # 1. Bucket dispatch
    payload_bucket = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="beer-sakthai/bucket-data",
        repo_type="bucket",
        updated_files=[{"path": "file.csv", "action": "add"}],
    )
    res_b = dispatch_webhook_event(payload_bucket)
    assert res_b["handlers"]["bucket_jobs"]["processed"] is False
    assert "bucket_jobs" in res_b["handlers"]

    # 2. Discussion dispatch
    payload_disc = _make_payload(
        action="create",
        scope="discussion",
        repo_name="beer-sakthai/model-data",
        repo_type="model",
        discussion_num=10,
    )
    res_d = dispatch_webhook_event(payload_disc)
    assert res_d["processed"] is False
    assert "discussion_bot" in res_d["handlers"]

    # 3. Model repo metadata review dispatch
    payload_model = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="beer-sakthai/model-data",
        repo_type="model",
    )
    res_m = dispatch_webhook_event(
        payload_model, repo_card_data={"license": "mit", "language": "en"}
    )
    assert res_m["processed"] is True
    assert "metadata_review" in res_m["handlers"]


# ---------------------------------------------------------------------------
# 7. Gateway Server & Router Integration
# ---------------------------------------------------------------------------


def test_gateway_server_hf_webhook_endpoint() -> None:
    cfg = GatewayConfig(
        host="127.0.0.1",
        port=0,
        bearer_token="bearer-token-123",
        hf_webhook_secret="hf-secret-xyz",
    )
    router = GatewayRouter(config=cfg)
    server = RuntimeGatewayServer(config=cfg, router=router)
    server.start(background=True)
    actual_port = server.port
    base_url = f"http://127.0.0.1:{actual_port}"

    try:
        # 1. Missing secret -> 401
        req = Request(
            f"{base_url}/v1/webhooks/huggingface",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_info:
            urlopen(req, timeout=5)
        assert exc_info.value.code == 401

        # 2. Valid secret and payload -> 200
        payload_data = json.dumps(
            {
                "event": {"action": "update", "scope": "repo.content"},
                "repo": {
                    "type": "dataset",
                    "name": "beer-sakthai/dataset-test",
                    "headSha": "abc111",
                },
            }
        ).encode("utf-8")
        req_valid = Request(
            f"{base_url}/v1/webhooks/huggingface",
            data=payload_data,
            headers={
                "Content-Type": "application/json",
                "X-Webhook-Secret": "hf-secret-xyz",
            },
            method="POST",
        )
        with urlopen(req_valid, timeout=5) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert data["ok"] is True
            assert data["summary"]["processed"] is True

        # 3. Test alias endpoint /webhooks/huggingface -> 200
        req_alias = Request(
            f"{base_url}/webhooks/huggingface",
            data=payload_data,
            headers={
                "Content-Type": "application/json",
                "X-Webhook-Secret": "hf-secret-xyz",
            },
            method="POST",
        )
        with urlopen(req_alias, timeout=5) as resp:
            assert resp.status == 200

    finally:
        server.shutdown()


# The webhook route skips the bearer check, so X-Webhook-Secret is the only thing
# in front of these body limits.
def _webhook_post(port: int, raw_body: bytes) -> tuple[int, dict[str, Any]]:
    req = Request(
        f"http://127.0.0.1:{port}/v1/webhooks/huggingface",
        data=raw_body,
        headers={"Content-Type": "application/json", "X-Webhook-Secret": "hf-secret-xyz"},
        method="POST",
    )
    with pytest.raises(HTTPError) as exc_info:
        urlopen(req, timeout=5)
    return exc_info.value.code, json.loads(exc_info.value.read().decode("utf-8"))


def test_gateway_hf_webhook_rejects_bad_bodies_before_dispatch() -> None:
    import socket

    cfg = GatewayConfig(
        host="127.0.0.1",
        port=0,
        bearer_token="bearer-token-123",
        hf_webhook_secret="hf-secret-xyz",
        max_request_body_bytes=64,
    )
    router = GatewayRouter(config=cfg)
    with (
        patch.object(router, "handle_webhook_huggingface") as dispatch,
        RuntimeGatewayServer(config=cfg, router=router) as server,
    ):
        status, data = _webhook_post(server.port, b"{" + b"x" * 100)
        assert status == 413
        assert "too large" in data["error"]

        status, data = _webhook_post(server.port, b"{not json")
        assert status == 400
        assert "Malformed JSON" in data["error"]

        # A Content-Length longer than the bytes actually sent. urllib always
        # sends the full body, so speak HTTP over a raw socket and half-close.
        with socket.create_connection(("127.0.0.1", server.port), timeout=5) as sock:
            sock.sendall(
                b"POST /v1/webhooks/huggingface HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"X-Webhook-Secret: hf-secret-xyz\r\n"
                b"Content-Length: 50\r\n\r\n"
                b"{}"
            )
            sock.shutdown(socket.SHUT_WR)
            response = b""
            while chunk := sock.recv(4096):
                response += chunk
        assert response.startswith(b"HTTP/1.0 400") or response.startswith(b"HTTP/1.1 400")
        assert b"Incomplete request body" in response

        dispatch.assert_not_called()


def test_dispatch_webhook_event_refreshes_portfolio_cache() -> None:
    payload = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="Nanthasit/sakthai-test-repo",
        repo_type="model",
    )
    with patch("sakthai.team.gateway.PortfolioCacheEngine.refresh_portfolio_cache") as mock_refresh:
        mock_refresh.return_value = {"status": "ok", "total_repos": 44}
        summary = dispatch_webhook_event(payload)
        assert summary["processed"] is True
        assert "portfolio_cache_refresh" in summary["handlers"]
        assert summary["handlers"]["portfolio_cache_refresh"]["processed"] is True
        assert summary["handlers"]["portfolio_cache_refresh"]["total_repos"] == 44
        mock_refresh.assert_called_once_with(owner="Nanthasit")


def test_dispatch_webhook_event_portfolio_cache_explicit_owner_and_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sakthai.gateway.webhooks import WebhookPayloadRepoOwner

    monkeypatch.setenv("HF_WEBHOOK_ALLOWED_OWNERS", "ExplicitOwner")
    payload = WebhookPayload(
        event=WebhookPayloadEvent(action="update", scope="repo.content"),
        repo=WebhookPayloadRepo(
            type="model",
            name="sakthai-test-repo",
            owner=WebhookPayloadRepoOwner(id="ExplicitOwner"),
            headSha="abc123",
        ),
    )
    with patch(
        "sakthai.team.gateway.PortfolioCacheEngine.refresh_portfolio_cache",
        side_effect=RuntimeError("cache db unavailable"),
    ) as mock_refresh:
        summary = dispatch_webhook_event(payload)

    mock_refresh.assert_called_once_with(owner="ExplicitOwner")
    refresh_res = summary["handlers"]["portfolio_cache_refresh"]
    assert refresh_res["processed"] is False
    assert "cache db unavailable" in refresh_res["error"]


def test_dispatch_webhook_event_enforces_allowed_owners(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sakthai.gateway.webhooks import WebhookPayloadRepoOwner

    monkeypatch.delenv("HF_WEBHOOK_ALLOWED_OWNERS", raising=False)
    other_payload = WebhookPayload(
        event=WebhookPayloadEvent(action="update", scope="repo.content"),
        repo=WebhookPayloadRepo(
            type="model",
            name="OtherOrg/model",
            owner=WebhookPayloadRepoOwner(id="OtherOrg"),
            headSha="abc123",
        ),
    )
    with patch("sakthai.team.gateway.PortfolioCacheEngine.refresh_portfolio_cache") as mock_refresh:
        summary = dispatch_webhook_event(other_payload)
    mock_refresh.assert_not_called()
    assert summary["handlers"]["portfolio_cache_refresh"] == {
        "processed": False,
        "error": "Repository owner is not allowlisted",
    }

    # Blank / separator-only env var falls back to default {"Nanthasit"}
    monkeypatch.setenv("HF_WEBHOOK_ALLOWED_OWNERS", " ,  ")
    default_payload = _make_payload(
        action="update",
        scope="repo.content",
        repo_name="Nanthasit/model",
        repo_type="model",
    )
    with patch(
        "sakthai.team.gateway.PortfolioCacheEngine.refresh_portfolio_cache",
        return_value={"status": "ok", "total_repos": 5},
    ) as mock_refresh:
        summary_default = dispatch_webhook_event(default_payload)
    mock_refresh.assert_called_once_with(owner="Nanthasit")
    assert summary_default["handlers"]["portfolio_cache_refresh"]["processed"] is True

    # Comma- and space-separated custom allowlist permits listed owner and blocks unlisted
    monkeypatch.setenv("HF_WEBHOOK_ALLOWED_OWNERS", "OrgA, OtherOrg  OrgC")
    with patch(
        "sakthai.team.gateway.PortfolioCacheEngine.refresh_portfolio_cache",
        return_value={"status": "ok", "total_repos": 7},
    ) as mock_refresh:
        summary_allowed = dispatch_webhook_event(other_payload)
    mock_refresh.assert_called_once_with(owner="OtherOrg")
    assert summary_allowed["handlers"]["portfolio_cache_refresh"]["processed"] is True


@pytest.mark.parametrize("bad_owner", ["../bad", "owner/slash", "..", ".", "a" * 65, "bad owner"])
def test_dispatch_webhook_event_rejects_invalid_owner(bad_owner: str) -> None:
    from sakthai.gateway.webhooks import WebhookPayloadRepoOwner

    payload = WebhookPayload(
        event=WebhookPayloadEvent(action="update", scope="repo.content"),
        repo=WebhookPayloadRepo(
            type="model",
            name="sakthai-test-repo",
            owner=WebhookPayloadRepoOwner(id=bad_owner),
            headSha="abc123",
        ),
    )
    with patch("sakthai.team.gateway.PortfolioCacheEngine.refresh_portfolio_cache") as mock_refresh:
        summary = dispatch_webhook_event(payload)

    mock_refresh.assert_not_called()
    refresh_res = summary["handlers"]["portfolio_cache_refresh"]
    assert refresh_res["processed"] is False
    assert "Invalid repository owner" in refresh_res["error"]


def test_process_webhook_request_deduplicates_replays() -> None:
    from sakthai.gateway.webhooks import _DELIVERY_CACHE, _WebhookDeliveryCache

    _DELIVERY_CACHE.clear()
    payload_dict = {
        "event": {"action": "update", "scope": "repo.content"},
        "repo": {"type": "dataset", "name": "beer-sakthai/dedup-test", "headSha": "dedup1"},
    }
    with patch("sakthai.gateway.webhooks.dispatch_webhook_event") as mock_dispatch:
        mock_dispatch.return_value = {"processed": True, "handlers": {}}
        # 1. Payload-digest dedup (no delivery header)
        c1, r1 = process_webhook_request(
            headers={"X-Webhook-Secret": "sec"},
            body=payload_dict,
            expected_secret="sec",
        )
        c2, r2 = process_webhook_request(
            headers={"X-Webhook-Secret": "sec"},
            body=payload_dict,
            expected_secret="sec",
        )
        assert c1 == 200 and r1["ok"] is True
        assert c2 == 200 and r2["deduplicated"] is True
        assert mock_dispatch.call_count == 1

        # 2. Header-based dedup
        c3, r3 = process_webhook_request(
            headers={"X-Webhook-Secret": "sec", "X-Webhook-Delivery": "deliv-42"},
            body=payload_dict,
            expected_secret="sec",
        )
        c4, r4 = process_webhook_request(
            headers={"X-Webhook-Secret": "sec", "X-Webhook-Delivery": "deliv-42"},
            body=payload_dict,
            expected_secret="sec",
        )
        assert c3 == 200 and "deduplicated" not in r3
        assert c4 == 200 and r4["deduplicated"] is True
        assert mock_dispatch.call_count == 2

    # 3. Bounded TTL cache expiry and eviction
    small_cache = _WebhookDeliveryCache(ttl_seconds=10.0, max_entries=2)
    assert small_cache.seen_or_record("k1", now=0.0) is False
    assert small_cache.seen_or_record("k1", now=5.0) is True
    assert small_cache.seen_or_record("k2", now=6.0) is False
    assert small_cache.seen_or_record("k3", now=7.0) is False  # evicts k1
    assert small_cache.seen_or_record("k1", now=8.0) is False
    assert small_cache.seen_or_record("k1", now=25.0) is False  # expired past TTL
    small_cache.clear()
