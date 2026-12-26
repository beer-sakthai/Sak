"""Hugging Face Hub Webhook ingestion and event dispatching engine.

Implements automated handlers for:
1. Auto-retrain: Recognizes dataset content updates (no training run is started yet).
2. Discussion bot: Recognizes discussions addressed to it (no reply is posted yet).
3. Metadata review: Validates README metadata YAML frontmatter on model/dataset updates.
4. Bucket jobs: Recognizes CSV/JSON files to convert to Parquet (no job is started yet).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..config import redact_secrets

logger = logging.getLogger(__name__)

_SAFE_OWNER_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_DEFAULT_ALLOWED_OWNERS: frozenset[str] = frozenset({"Nanthasit"})
_DELIVERY_HEADER_NAMES = (
    "x-webhook-delivery",
    "x-huggingface-delivery",
    "x-delivery-id",
    "x-request-id",
)
WEBHOOK_DEDUP_TTL_SECONDS = 300.0
WEBHOOK_DEDUP_MAX_ENTRIES = 1024


class _WebhookDeliveryCache:
    """Thread-safe bounded TTL cache to deduplicate replayed webhook deliveries."""

    def __init__(
        self,
        *,
        ttl_seconds: float = WEBHOOK_DEDUP_TTL_SECONDS,
        max_entries: int = WEBHOOK_DEDUP_MAX_ENTRIES,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, float] = OrderedDict()

    def seen_or_record(self, key: str, *, now: float | None = None) -> bool:
        """Return True if ``key`` was already seen within TTL; otherwise record it."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            self._prune_locked(ts)
            if key in self._entries:
                self._entries.move_to_end(key)
                return True
            if len(self._entries) >= self._max_entries:
                self._entries.popitem(last=False)
            self._entries[key] = ts
            return False

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def _prune_locked(self, now: float) -> None:
        expired = [k for k, ts in self._entries.items() if now - ts > self._ttl_seconds]
        for k in expired:
            del self._entries[k]


_DELIVERY_CACHE = _WebhookDeliveryCache()


def _extract_delivery_key(headers: dict[str, str], body: dict[str, Any]) -> str:
    for k, v in headers.items():
        if k.lower() in _DELIVERY_HEADER_NAMES and v.strip():
            return f"hdr:{v.strip()}"
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return f"sha256:{hashlib.sha256(canonical).hexdigest()}"


# ---------------------------------------------------------------------------
# Pydantic Payload Schemas (Strictly aligned with Hugging Face Webhooks spec)
# ---------------------------------------------------------------------------


class WebhookPayloadEvent(BaseModel):
    """Event descriptor indicating action and scope."""

    model_config = ConfigDict(extra="ignore")

    action: Literal["create", "update", "delete", "move"] | str
    scope: str = Field(
        ...,
        description=(
            "Scope of the event, e.g., 'repo', 'repo.content', 'repo.config', "
            "'discussion', 'discussion.comment'"
        ),
    )


class WebhookPayloadRepoUrl(BaseModel):
    """URLs associated with the repository."""

    model_config = ConfigDict(extra="ignore")

    web: str | None = None
    api: str | None = None


class WebhookPayloadRepoOwner(BaseModel):
    """Owner metadata for repository."""

    model_config = ConfigDict(extra="ignore")

    id: str | None = None


class WebhookPayloadRepo(BaseModel):
    """Repository metadata in the webhook event."""

    model_config = ConfigDict(extra="ignore")

    type: Literal["model", "dataset", "space", "bucket"] | str
    name: str
    id: str | None = None
    private: bool = False
    headSha: str | None = None
    url: WebhookPayloadRepoUrl | None = None
    owner: WebhookPayloadRepoOwner | None = None


class WebhookPayloadDiscussion(BaseModel):
    """Discussion or Pull Request metadata."""

    model_config = ConfigDict(extra="ignore")

    id: str | None = None
    title: str | None = None
    url: dict[str, str] | None = None
    status: str | None = "open"
    author: dict[str, Any] | None = None
    num: int | None = None
    isPullRequest: bool = False
    changes: dict[str, Any] | None = None


class WebhookPayloadComment(BaseModel):
    """Discussion comment details."""

    model_config = ConfigDict(extra="ignore")

    id: str | None = None
    author: dict[str, Any] | None = None
    content: str | None = None
    hidden: bool = False
    url: dict[str, str] | None = None


class WebhookPayloadUpdatedFile(BaseModel):
    """Updated file metadata in bucket or repo update events."""

    model_config = ConfigDict(extra="ignore")

    path: str
    action: Literal["add", "modify", "delete"] | str
    xetHash: str | None = None
    size: int | None = None


class WebhookPayload(BaseModel):
    """Top-level Hugging Face Webhook JSON payload."""

    model_config = ConfigDict(extra="ignore")

    event: WebhookPayloadEvent
    repo: WebhookPayloadRepo
    discussion: WebhookPayloadDiscussion | None = None
    comment: WebhookPayloadComment | None = None
    webhook: dict[str, Any] | None = None
    updatedFiles: list[WebhookPayloadUpdatedFile] | None = None


# ---------------------------------------------------------------------------
# Security & Verification
# ---------------------------------------------------------------------------


def verify_webhook_secret(header_secret: str | None, expected_secret: str | None) -> bool:
    """Verify X-Webhook-Secret using constant-time comparison.

    Fails closed if either secret is empty, None, or mismatched.
    """
    if not header_secret or not expected_secret:
        return False
    return secrets.compare_digest(
        header_secret.encode("utf-8"),
        expected_secret.encode("utf-8"),
    )


# ---------------------------------------------------------------------------
# Specialized Webhook Event Handlers
# ---------------------------------------------------------------------------


def handle_auto_retrain(
    payload: WebhookPayload,
    target_dataset: str | None = None,
    base_model: str = "microsoft/resnet-50",
) -> dict[str, Any]:
    """Recognize dataset updates that should retrain a model. No training is started yet.

    Triggered when:
    - event.action == "update"
    - event.scope starts with "repo.content"
    - repo.type == "dataset"
    - repo.name matches target_dataset (if specified)
    """
    is_content_update = (
        payload.event.action == "update"
        and payload.event.scope.startswith("repo.content")
        and payload.repo.type == "dataset"
    )
    if not is_content_update:
        return {
            "processed": False,
            "handler": "auto_retrain",
            "reason": "Event is not a dataset content update",
        }

    if target_dataset and payload.repo.name != target_dataset:
        return {
            "processed": False,
            "handler": "auto_retrain",
            "reason": f"Dataset '{payload.repo.name}' does not match target '{target_dataset}'",
        }

    head_sha = payload.repo.headSha or "latest"
    logger.info(
        "Dataset %s updated (headSha=%s, base model %s); auto-retrain is not implemented",
        payload.repo.name,
        head_sha,
        base_model,
    )

    return {
        "processed": False,
        "handler": "auto_retrain",
        "dataset": payload.repo.name,
        "head_sha": head_sha,
        "base_model": base_model,
        "status": "not_implemented",
        "reason": "No training backend is connected; nothing was started",
    }


def handle_discussion_bot(
    payload: WebhookPayload,
    bot_username: str = "@sakthai_agent_bot",
    bot_author_id: str | None = None,
) -> dict[str, Any]:
    """Recognize discussions addressed to the bot. No reply is posted yet.

    Triggered when:
    - event.scope in ("discussion", "discussion.comment")
    - event.action in ("create", "update")
    - comment mentions bot_username (or discussion is opened)
    - avoids infinite reply loops by ignoring comments authored by bot itself
    """
    scope = payload.event.scope
    if scope not in ("discussion", "discussion.comment"):
        return {
            "processed": False,
            "handler": "discussion_bot",
            "reason": f"Scope '{scope}' is not a discussion or comment",
        }

    if payload.event.action not in ("create", "update"):
        return {
            "processed": False,
            "handler": "discussion_bot",
            "reason": f"Action '{payload.event.action}' not supported for discussion bot",
        }

    # Prevent loop if comment is authored by bot itself
    comment = payload.comment
    if comment and comment.author:
        author_id = str(comment.author.get("id") or comment.author.get("name") or "")
        if bot_author_id and author_id == bot_author_id:
            return {
                "processed": False,
                "handler": "discussion_bot",
                "reason": "Self-authored comment ignored to prevent loop",
            }

    content = comment.content if comment else None
    disc = payload.discussion
    num = disc.num if disc else None

    # Check if comment mentions bot or is a new discussion
    is_mentioned = content and (bot_username in content or bot_username.lstrip("@") in content)
    is_new_discussion = scope == "discussion" and payload.event.action == "create"

    if not (is_mentioned or is_new_discussion):
        return {
            "processed": False,
            "handler": "discussion_bot",
            "reason": f"Bot username '{bot_username}' not mentioned",
        }

    logger.info(
        "Discussion bot addressed in repo %s discussion #%s; replying is not implemented",
        payload.repo.name,
        num,
    )

    return {
        "processed": False,
        "handler": "discussion_bot",
        "repo": payload.repo.name,
        "discussion_num": num,
        "status": "not_implemented",
        "reason": "Replying to discussions is not connected; nothing was posted",
    }


def handle_metadata_review(
    payload: WebhookPayload,
    repo_card_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Perform automated metadata quality checks and format a review comment.

    Checks essential fields in model/dataset README frontmatter:
    - license (required)
    - language (required)
    - tags (recommended)
    - description (recommended)
    """
    if payload.repo.type not in ("model", "dataset"):
        return {
            "processed": False,
            "handler": "metadata_review",
            "reason": f"Repo type '{payload.repo.type}' does not require metadata card review",
        }

    data = repo_card_data or {}
    checks: dict[str, bool] = {
        "license": bool(data.get("license")),
        "language": bool(data.get("language")),
        "tags": bool(data.get("tags")),
        "description": bool(data.get("description")),
    }

    critical_passed = checks["license"] and checks["language"]
    all_passed = all(checks.values())

    report_lines = [
        f"### 📋 Automated Metadata Quality Review for `{payload.repo.name}`",
        "",
        "| Field | Status | Detail |",
        "|---|---|---|",
        f"| **License** | {'✅ PASS' if checks['license'] else '❌ MISSING'} | {data.get('license', 'Unspecified')} |",
        f"| **Language** | {'✅ PASS' if checks['language'] else '❌ MISSING'} | {data.get('language', 'Unspecified')} |",
        f"| **Tags** | {'✅ PASS' if checks['tags'] else '⚠️ EMPTY'} | {len(data.get('tags') or [])} tags |",
        f"| **Description** | {'✅ PASS' if checks['description'] else '⚠️ EMPTY'} | {'Present' if checks['description'] else 'Omitted'} |",
        "",
    ]

    if all_passed:
        report_lines.append("**Result:** ✅ **Approved.** All metadata criteria met.")
        status = "approved"
    elif critical_passed:
        report_lines.append(
            "**Result:** ⚠️ **Passing with Warnings.** Consider adding tags/description."
        )
        status = "warning"
    else:
        report_lines.append(
            "**Result:** ❌ **Action Required.** Missing mandatory license/language metadata."
        )
        status = "changes_requested"

    report_md = "\n".join(report_lines)

    return {
        "processed": True,
        "handler": "metadata_review",
        "action": "review_generated",
        "repo": payload.repo.name,
        "repo_type": payload.repo.type,
        "status": status,
        "checks": checks,
        "report": report_md,
    }


def handle_bucket_job(payload: WebhookPayload) -> dict[str, Any]:
    """Recognize bucket files to convert to Parquet. No conversion job is started yet.

    Triggered when:
    - repo.type == "bucket" or updatedFiles list is present
    - identifies newly added/modified CSV and JSON files for batch job execution
    """
    is_bucket = payload.repo.type == "bucket" or bool(payload.updatedFiles)
    if not is_bucket:
        return {
            "processed": False,
            "handler": "bucket_jobs",
            "reason": "Not a storage bucket event",
        }

    files = payload.updatedFiles or []
    transformable_files = [
        f
        for f in files
        if f.action in ("add", "modify")
        and any(f.path.lower().endswith(ext) for ext in (".csv", ".json", ".tsv"))
    ]

    logger.info(
        "Bucket job dispatcher found %d transformable files in bucket %s",
        len(transformable_files),
        payload.repo.name,
    )

    return {
        "processed": False,
        "handler": "bucket_jobs",
        "bucket": payload.repo.name,
        "total_files": len(files),
        "transformable_count": len(transformable_files),
        "target_format": "parquet",
        "status": "not_implemented" if transformable_files else "no_op",
        "reason": "No batch-job backend is connected; nothing was started",
    }


# ---------------------------------------------------------------------------
# Master Dispatcher
# ---------------------------------------------------------------------------


def _allowed_webhook_owners() -> frozenset[str]:
    """Return allowed HF repository owners for webhook-triggered portfolio cache refresh.

    Reads ``HF_WEBHOOK_ALLOWED_OWNERS`` (comma- or whitespace-separated); defaults to
    ``{"Nanthasit"}`` when unset or blank.
    """
    raw = os.environ.get("HF_WEBHOOK_ALLOWED_OWNERS", "")
    owners = {tok for tok in re.split(r"[\s,]+", raw.strip()) if tok}
    return frozenset(owners) if owners else _DEFAULT_ALLOWED_OWNERS


def dispatch_webhook_event(
    payload: WebhookPayload,
    repo_card_data: dict[str, Any] | None = None,
    target_dataset: str | None = None,
    bot_username: str = "@sakthai_agent_bot",
) -> dict[str, Any]:
    """Dispatch webhook event to appropriate handlers and return consolidated summary."""
    results: dict[str, Any] = {}

    # 1. Bucket Job check
    if payload.repo.type == "bucket" or payload.updatedFiles:
        results["bucket_jobs"] = handle_bucket_job(payload)

    # 2. Auto-Retrain check (dataset updates)
    if payload.repo.type == "dataset" and payload.event.scope.startswith("repo.content"):
        results["auto_retrain"] = handle_auto_retrain(payload, target_dataset=target_dataset)

    # 3. Discussion / Community Bot check
    if payload.event.scope in ("discussion", "discussion.comment"):
        results["discussion_bot"] = handle_discussion_bot(payload, bot_username=bot_username)

    # 4. Metadata Review check (model / dataset repository updates)
    if payload.repo.type in ("model", "dataset") and (
        payload.event.scope == "repo" or payload.event.scope.startswith("repo.content")
    ):
        results["metadata_review"] = handle_metadata_review(payload, repo_card_data=repo_card_data)

    # 5. Gate 1 Portfolio Cache Auto-Refresh (Hugging Face repo update)
    if payload.event.scope == "repo" or payload.event.scope.startswith("repo."):
        raw_owner = (
            payload.repo.owner.id if (payload.repo.owner and payload.repo.owner.id) else None
        )
        if not raw_owner and "/" in payload.repo.name:
            raw_owner = payload.repo.name.split("/")[0]
        owner = raw_owner or "Nanthasit"
        if not _SAFE_OWNER_RE.fullmatch(owner) or owner in (".", ".."):
            logger.warning(
                "Rejected invalid webhook repo owner %r for portfolio cache refresh", owner
            )
            results["portfolio_cache_refresh"] = {
                "processed": False,
                "error": "Invalid repository owner",
            }
        elif owner not in _allowed_webhook_owners():
            logger.warning(
                "Rejected non-allowlisted webhook repo owner %r for portfolio cache refresh",
                owner,
            )
            results["portfolio_cache_refresh"] = {
                "processed": False,
                "error": "Repository owner is not allowlisted",
            }
        else:
            try:
                from ..team.gateway import PortfolioCacheEngine

                cache_engine = PortfolioCacheEngine()
                refresh_res = cache_engine.refresh_portfolio_cache(owner=owner)
                results["portfolio_cache_refresh"] = {
                    "processed": True,
                    "owner": owner,
                    "total_repos": refresh_res.get("total_repos", 0),
                }
            except Exception as exc:
                logger.warning(
                    "Portfolio cache auto-refresh on webhook failed: %s", redact_secrets(str(exc))
                )
                results["portfolio_cache_refresh"] = {
                    "processed": False,
                    "error": redact_secrets(str(exc)),
                }

    return {
        "processed": any(r.get("processed") for r in results.values()),
        "event_scope": payload.event.scope,
        "event_action": payload.event.action,
        "repo_name": payload.repo.name,
        "handlers": results,
    }


def process_webhook_request(
    headers: dict[str, str],
    body: dict[str, Any],
    expected_secret: str | None = None,
    bot_username: str = "@sakthai_agent_bot",
    target_dataset: str | None = None,
    repo_card_data: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Verify and process incoming HTTP webhook request.

    Returns:
        (http_status_code, response_dict)
    """
    secret = (
        expected_secret or os.environ.get("HF_WEBHOOK_SECRET") or os.environ.get("WEBHOOK_SECRET")
    )

    # Match case-insensitively for X-Webhook-Secret
    header_secret = None
    for k, v in headers.items():
        if k.lower() == "x-webhook-secret":
            header_secret = v
            break

    if not verify_webhook_secret(header_secret, secret):
        return 401, {"error": "Unauthorized: Invalid or missing X-Webhook-Secret", "ok": False}

    try:
        payload = WebhookPayload.model_validate(body)
    except Exception as exc:
        logger.warning("Invalid Hugging Face Webhook payload: %s", exc)
        return 400, {"error": f"Invalid webhook payload: {exc}", "ok": False}

    delivery_key = _extract_delivery_key(headers, body)
    if _DELIVERY_CACHE.seen_or_record(delivery_key):
        logger.info("Duplicate Hugging Face webhook delivery ignored (key=%s)", delivery_key)
        return 200, {
            "ok": True,
            "deduplicated": True,
            "summary": {
                "processed": False,
                "reason": "Duplicate webhook delivery ignored",
            },
        }

    summary = dispatch_webhook_event(
        payload,
        repo_card_data=repo_card_data,
        target_dataset=target_dataset,
        bot_username=bot_username,
    )
    return 200, {"ok": True, "summary": summary}
