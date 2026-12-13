"""FastAPI HTTP Gateway implementing the Model Context Protocol (MCP) RemoteMCPServer."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from sak_mcp_gateway.auth import AuthenticationError, EntraJWTValidator
from sak_mcp_gateway.config import GatewayConfig
from sak_mcp_gateway.tools import TOOL_DEFINITIONS, execute_tool

logger = logging.getLogger(__name__)

#: Value the config falls back to when no real Entra audience is supplied.
PLACEHOLDER_AUDIENCE = "api://YOUR_DOMAIN.example"
PLACEHOLDER_PUBLIC_HOST = "YOUR_DOMAIN.example"


def create_app(config: GatewayConfig | None = None) -> FastAPI:
    cfg = config or GatewayConfig.from_env()
    validator = EntraJWTValidator(cfg)
    app = FastAPI(title="Sak MCP Gateway", version="1.0.0")

    async def get_token_claims(authorization: str | None = Header(None)) -> dict[str, Any]:
        if not authorization:
            raise HTTPException(status_code=401, detail="Missing Authorization header")
        parts = authorization.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise HTTPException(
                status_code=401,
                detail="Invalid Authorization header format. Expected 'Bearer <token>'",
            )
        token = parts[1]
        try:
            # Token validation can hit the network (the Entra JWKS endpoint).
            # Run it in a worker thread so a slow identity provider never
            # blocks the event loop — otherwise every other in-flight request
            # waits for it. See docs/audits/gateway-latency-audit-2026-12-13.md.
            return await run_in_threadpool(validator.validate_token, token)
        except AuthenticationError as err:
            raise HTTPException(status_code=401, detail=str(err)) from err

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "healthy",
            "service": "sak-mcp-gateway",
            "public_host": cfg.public_host,
            "version": "1.0.0",
            # False when the gateway still carries placeholder Entra config:
            # it boots and answers /health, but every real token is rejected
            # by the audience check.
            "auth_configured": not (
                cfg.entra_audience == PLACEHOLDER_AUDIENCE
                or cfg.public_host == PLACEHOLDER_PUBLIC_HOST
            ),
        }

    @app.post("/mcp")
    async def mcp_endpoint(
        request: Request,
        claims: dict[str, Any] = Depends(get_token_claims),  # noqa: B008
    ) -> Response:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(
                status_code=400,
                content={
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error"},
                },
            )

        req_id = body.get("id")
        method = body.get("method")
        params = body.get("params") or {}

        if not method:
            return JSONResponse(
                status_code=400,
                content={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32600, "message": "Invalid Request: missing method"},
                },
            )

        if method == "initialize":
            result = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "sak-mcp-gateway", "version": "1.0.0"},
            }
            return JSONResponse(content={"jsonrpc": "2.0", "id": req_id, "result": result})

        if method == "tools/list":
            return JSONResponse(
                content={"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}
            )

        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments") or {}
            try:
                out = execute_tool(tool_name, arguments)
                return JSONResponse(
                    content={
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(out, indent=2)}],
                            "isError": not out.get("ok", True),
                        },
                    }
                )
            except Exception:
                logger.exception("Error executing MCP tool")
                return JSONResponse(
                    content={
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": f"Error executing tool '{tool_name}'.",
                                }
                            ],
                            "isError": True,
                        },
                    }
                )

        return JSONResponse(
            content={
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method '{method}' not found"},
            },
        )

    return app


app = create_app()
