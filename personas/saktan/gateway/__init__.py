"""SakThai Runtime Gateway package.

Provides an OpenAI-compatible and REST API Gateway interface to House of Sak
agents, model tiers, and tools with DataLossGuardrail security.

The names in ``__all__`` are imported on first use. Importing them all here
loaded the router, and with it the ``mcp`` and ``google.antigravity`` SDKs, for
callers that only wanted :mod:`sakthai.gateway.config`: about 1.2 s each time.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .bench import GatewayTelemetryTracker, run_gateway_benchmark
    from .config import GatewayConfig, resolve_gateway_config
    from .memory import GatewayMemoryManager
    from .router import GatewayRouter
    from .server import RuntimeGatewayServer
    from .voice import VOICE_PROFILES, GatewayVoiceHandler
    from .webhooks import (
        WebhookPayload,
        dispatch_webhook_event,
        handle_auto_retrain,
        handle_bucket_job,
        handle_discussion_bot,
        handle_metadata_review,
        process_webhook_request,
        verify_webhook_secret,
    )

# tests/test_gateway_lazy.py keeps this in step with `__all__`.
_SUBMODULE_EXPORTS = {
    ".bench": ("GatewayTelemetryTracker", "run_gateway_benchmark"),
    ".config": ("GatewayConfig", "resolve_gateway_config"),
    ".memory": ("GatewayMemoryManager",),
    ".router": ("GatewayRouter",),
    ".server": ("RuntimeGatewayServer",),
    ".voice": ("VOICE_PROFILES", "GatewayVoiceHandler"),
    ".webhooks": (
        "WebhookPayload",
        "dispatch_webhook_event",
        "handle_auto_retrain",
        "handle_bucket_job",
        "handle_discussion_bot",
        "handle_metadata_review",
        "process_webhook_request",
        "verify_webhook_secret",
    ),
}
_EXPORTS = {name: module for module, names in _SUBMODULE_EXPORTS.items() for name in names}


def __getattr__(name: str) -> object:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(_EXPORTS[name], __name__), name)


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})


def create_gateway_server(
    host: str | None = None,
    port: int | None = None,
    bearer_token: str | None = None,
    cors_origin: str | None = None,
    default_persona: str | None = None,
) -> RuntimeGatewayServer:
    """Convenience factory to construct and return a RuntimeGatewayServer."""
    from .config import resolve_gateway_config
    from .router import GatewayRouter
    from .server import RuntimeGatewayServer

    cfg = resolve_gateway_config(
        host=host,
        port=port,
        bearer_token=bearer_token,
        cors_origin=cors_origin,
        default_persona=default_persona,
    )
    router = GatewayRouter(config=cfg)
    return RuntimeGatewayServer(config=cfg, router=router)


__all__ = [
    "VOICE_PROFILES",
    "GatewayConfig",
    "GatewayMemoryManager",
    "GatewayRouter",
    "GatewayTelemetryTracker",
    "GatewayVoiceHandler",
    "RuntimeGatewayServer",
    "WebhookPayload",
    "create_gateway_server",
    "dispatch_webhook_event",
    "handle_auto_retrain",
    "handle_bucket_job",
    "handle_discussion_bot",
    "handle_metadata_review",
    "process_webhook_request",
    "resolve_gateway_config",
    "run_gateway_benchmark",
    "verify_webhook_secret",
]
