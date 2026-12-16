"""Provider backends for the agent loop.

Each provider lives in its own module and owns its API call, message adaptation,
and retry handling. This package also resolves *which* provider to use
(:func:`detect_provider`) and builds its client (:func:`build_client`), keeping
all provider-specific concerns out of the orchestration loop.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from ... import __version__
from ...auth import (
    AuthError,
    anthropic_credential_source,
    codex_auth_mode,
    codex_credential_source,
    gateway_credential_source,
    huggingface_credential_source,
    load_codex_account_id,
    local_credential_source,
    normalize_provider,
    openai_credential_source,
    opencode_credential_source,
    resolve_anthropic_client,
    resolve_codex_credentials,
    resolve_local_credentials,
    resolve_ollama_credentials,
    resolve_opencode_credentials,
)
from ...config import opencode_session_override
from .anthropic_provider import call_anthropic
from .base import (
    AgentError,
    Block,
    Response,
    block_field,
    find_tool_name_by_id,
    is_retryable,
    with_retry,
)
from .gateway_provider import call_gateway
from .gemini_provider import (
    FREE_TIER_GEMINI_MODELS,
    LEGACY_GEMINI_MODELS,
    PAID_ONLY_GEMINI_MODELS,
    call_gemini,
    call_gemini_decision,
    call_gemini_interaction,
    is_free_tier_model,
    to_gemini_contents,
)
from .openai_provider import call_openai_compat, to_openai_messages

__all__ = [
    "AgentError",
    "Block",
    "FREE_TIER_GEMINI_MODELS",
    "LEGACY_GEMINI_MODELS",
    "PAID_ONLY_GEMINI_MODELS",
    "Response",
    "block_field",
    "build_client",
    "call_anthropic",
    "call_gateway",
    "call_gemini",
    "call_gemini_decision",
    "call_gemini_interaction",
    "call_openai_compat",
    "detect_provider",
    "find_tool_name_by_id",
    "is_free_tier_model",
    "is_retryable",
    "resolve_gcp_project",
    "to_gemini_contents",
    "to_openai_messages",
    "with_retry",
]

OPENAI_COMPAT_KEYWORDS = {
    "openai",
    "gpt-",
    "qwen",
    "llama",
    "deepseek",
    "mistral",
    "gemma",
}


def resolve_gcp_project() -> str | None:
    """Return the active GCP project from env or gcloud config, or None."""
    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    if project:
        return project
    import subprocess

    try:
        found = subprocess.check_output(
            ["gcloud", "config", "get-value", "project"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
    except Exception:
        return None
    return found or None


def _detect_from_model_name(model: str) -> str | None:
    """Detect provider from model name hints."""
    model_lower = model.lower()
    if model_lower.startswith("gateway"):
        return "gateway"
    if model_lower.startswith("local/"):
        return "local"
    if model_lower.startswith(("hf/", "huggingface/")):
        return "huggingface"
    if model_lower.startswith(("opencode/", "opencode:")):
        return "opencode"
    if model_lower.startswith(("codex/", "codex:")) or "codex" in model_lower:
        return "codex"
    if "ollama" in model_lower:
        return "ollama"
    if "gemini" in model_lower:
        return "google"
    if any(keyword in model_lower for keyword in OPENAI_COMPAT_KEYWORDS):
        return "openai"
    return None


def _detect_from_client_type(client: Any) -> str | None:
    """Detect provider from the type of an injected client."""
    if client is None:
        return None
    module = client.__class__.__module__
    if "google.genai" in module:
        return "google"
    if "gateway" in module or client.__class__.__name__ == "GatewayClient":
        return "gateway"
    if "openai" in module:
        return "openai"
    # Any other client is assumed to be Anthropic-compatible.
    return "anthropic"


def _detect_from_credentials() -> str | None:
    """Detect provider by checking for available credentials."""
    if gateway_credential_source() is not None:
        return "gateway"
    if huggingface_credential_source() is not None:
        return "huggingface"
    if local_credential_source() is not None:
        return "local"
    if os.environ.get("OLLAMA_HOST"):
        return "ollama"
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "google"
    if openai_credential_source() is not None:
        return "openai"
    if anthropic_credential_source() is not None:
        return "anthropic"
    if codex_credential_source() not in (None, "openai_api_key"):
        return "codex"
    if opencode_credential_source() is not None:
        return "opencode"
    return None


def detect_provider(client: Any | None, model: str) -> str:
    """Choose a provider when the caller didn't.

    Detection runs in priority order: an explicit model-name hint
    (``gateway``/``local/``/``ollama``/``gemini``/OpenAI-compat keywords) wins
    first, then the type of an injected client, then whichever credential is
    configured. Falls back to ``anthropic`` when nothing else matches.
    """
    # The order of these checks defines the detection priority.
    checks: list[Callable[[], str | None]] = [
        lambda: _detect_from_model_name(model),
        lambda: _detect_from_client_type(client),
        _detect_from_credentials,
    ]

    for check in checks:
        if provider := check():
            return provider

    return "anthropic"


def _openai_compat_client(api_base: str, api_key: str) -> Any:
    """Build an httpx client for an OpenAI-compatible endpoint (OpenAI/Ollama/gateway)."""
    import httpx

    return httpx.Client(
        base_url=api_base,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        timeout=120.0,
    )


def _build_google_client() -> Any:
    """Build a Google Gemini client, trying API key then OAuth."""
    from google import genai

    # Try API key first
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if api_key:
        try:
            return genai.Client(api_key=api_key)
        except Exception as exc:
            raise AgentError(f"Failed to initialize Google Gemini client: {exc}") from exc

    # Fallback to Gemini CLI OAuth token
    from google.oauth2.credentials import Credentials

    from ...auth import load_gemini_cli_token

    token = load_gemini_cli_token()
    if not token:
        raise AgentError(
            "Missing credentials for Google Gemini. Either set GEMINI_API_KEY / "
            "GOOGLE_API_KEY, or run `gemini auth login` to authenticate via the CLI."
        )

    project = resolve_gcp_project()
    if not project:
        raise AgentError(
            "Missing GCP Project ID. Please configure GOOGLE_CLOUD_PROJECT "
            "or set your active gcloud project with `gcloud config set project <id>`."
        )

    try:
        credentials: Credentials = Credentials(token=token)  # type: ignore[no-untyped-call]
        return genai.Client(
            vertexai=True,
            project=project,
            location=os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1"),
            credentials=credentials,
        )
    except Exception as exc:
        raise AgentError(f"Failed to initialize Google Gemini client with OAuth: {exc}") from exc


def _build_openai_compat_client(provider: str) -> Any:
    """Build a client for OpenAI-compatible providers (OpenAI, Gateway)."""
    from ...auth import resolve_openai_credentials

    try:
        api_base, api_key = resolve_openai_credentials()
    except AuthError as exc:
        raise AgentError(str(exc)) from exc
    return _openai_compat_client(api_base, api_key)


def _build_anthropic_client() -> Any:
    """Build an Anthropic client."""
    try:
        return resolve_anthropic_client()
    except AuthError as exc:
        raise AgentError(str(exc)) from exc


def _build_ollama_client() -> Any:
    """Build a client for a local Ollama instance."""
    try:
        api_base, api_key = resolve_ollama_credentials()
    except AuthError as exc:
        raise AgentError(str(exc)) from exc

    return _openai_compat_client(api_base, api_key)


def _build_local_client() -> Any:
    """Build a client for a custom local OpenAI-compatible model."""
    try:
        api_base, api_key = resolve_local_credentials()
    except AuthError as exc:
        raise AgentError(str(exc)) from exc

    return _openai_compat_client(api_base, api_key)


def _build_gateway_client() -> Any:
    """Build a client for an OpenAI-compatible AI gateway."""
    from ...auth import resolve_gateway_credentials
    from ...client.gateway import GatewayClient

    try:
        api_base, api_key = resolve_gateway_credentials()
    except AuthError as exc:
        raise AgentError(str(exc)) from exc

    return GatewayClient(base_url=api_base, api_token=api_key)


def _build_huggingface_client() -> Any:
    """Build a client for the Hugging Face Inference Providers router."""
    from ...auth import resolve_huggingface_credentials

    try:
        api_base, api_key = resolve_huggingface_credentials()
    except AuthError as exc:
        raise AgentError(str(exc)) from exc

    return _openai_compat_client(api_base, api_key)


def _build_codex_client() -> Any:
    """Build an httpx client for OpenAI Codex credentials (ChatGPT OAuth or API key)."""
    try:
        api_base, api_key = resolve_codex_credentials()
    except AuthError as exc:
        raise AgentError(str(exc)) from exc

    client = _openai_compat_client(api_base, api_key)
    if codex_auth_mode() == "chatgpt_oauth":
        account_id = load_codex_account_id()
        if account_id:
            client.headers["ChatGPT-Account-Id"] = account_id
    if "/backend-api/codex" in api_base:
        client.headers["OpenAI-Beta"] = "responses=experimental"
        client.headers["originator"] = "codex_cli_rs"
    return client


_OPENCODE_SESSION: ContextVar[str | None] = ContextVar("opencode_session", default=None)


@contextmanager
def opencode_session(session_id: str | None) -> Iterator[None]:
    """Pin ``x-opencode-session`` for clients built inside the block.

    ``run_agent()`` builds a new client per call, so a multi-turn caller (the
    chat REPL, the TUI, a Telegram chat) wraps its turns in this to keep one ID
    per conversation. Outside it, each client gets a fresh ID (one run = one
    conversation). ``None`` clears an enclosing pin, so a delegated run starts
    its own conversation instead of joining its parent's.
    """
    token = _OPENCODE_SESSION.set(session_id)
    try:
        yield
    finally:
        _OPENCODE_SESSION.reset(token)


def _build_opencode_client() -> Any:
    """Build an httpx client for OpenCode Zen/Go endpoints."""
    try:
        api_base, api_key = resolve_opencode_credentials()
    except AuthError as exc:
        raise AgentError(str(exc)) from exc

    client = _openai_compat_client(api_base, api_key)
    # OpenCode Go rejects requests without a stable per-conversation session ID
    # and asks third-party agents to identify themselves. Precedence: explicit
    # env override, then the conversation pinned by opencode_session(), then a
    # fresh ID (a standalone run_agent() call is one conversation). The env
    # override is a deliberate global opt-in: while set, every conversation in
    # the process shares that one ID, including separate Telegram chats.
    client.headers["x-opencode-session"] = (
        opencode_session_override() or _OPENCODE_SESSION.get() or str(uuid.uuid4())
    )
    client.headers["User-Agent"] = f"sakthai-agent/{__version__}"
    return client


def build_client(provider: str, client: Any | None) -> Any:
    """Construct the SDK client for ``provider``, or return an injected one.

    Missing or unusable credentials raise :class:`AgentError` with a clear
    message rather than a raw SDK traceback.
    """
    if client is not None:
        return client

    canonical = normalize_provider(provider)
    if canonical == "google":
        return _build_google_client()
    if canonical == "openai":
        return _build_openai_compat_client(canonical)
    if canonical == "codex":
        return _build_codex_client()
    if canonical == "opencode":
        return _build_opencode_client()
    if canonical == "gateway":
        return _build_gateway_client()
    if canonical == "huggingface":
        return _build_huggingface_client()
    if canonical == "ollama":
        return _build_ollama_client()
    if canonical == "local":
        return _build_local_client()

    # Default to Anthropic
    return _build_anthropic_client()
