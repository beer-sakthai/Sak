"""CLI commands for the SakThai Runtime Gateway."""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any, NoReturn
from urllib.parse import urlsplit

import click

from ..config import redact_secrets, register_secret
from ..gateway.config import resolve_gateway_config
from ._complete import complete_persona
from ._output import EXIT_ERROR, EXIT_OK, OutputContext, output_options, passthrough_options


def __getattr__(name: str) -> object:
    """Import the server class on first use: it brings in the router and the MCP SDK.

    It stays an attribute of this module because that is where tests replace it.
    """
    if name != "RuntimeGatewayServer":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from ..gateway.server import RuntimeGatewayServer

    return RuntimeGatewayServer


def _gateway_url(_ctx: click.Context, _param: click.Parameter, value: str) -> str:
    """Accept only http(s): ``urlopen`` would also read ``file:`` and ``ftp:`` URLs."""
    try:
        parts = urlsplit(value)
        valid = parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:  # such as an unclosed IPv6 bracket
        valid = False
    if not valid:
        raise click.BadParameter("must be an http:// or https:// URL.")
    return value.rstrip("/")


def _hide_token(_ctx: click.Context, _param: click.Parameter, value: str | None) -> str | None:
    """Have the token masked wherever an error quotes a request or a response."""
    if value:
        register_secret(value)
    return value


def _client_options(fn: Any) -> Any:
    """Add ``--url`` and ``--token`` to a command that calls a running gateway."""
    fn = click.option(
        "--token", "-t", default=None, callback=_hide_token, help="Optional Bearer token."
    )(fn)
    return click.option(
        "--url",
        "-u",
        default="http://127.0.0.1:8080",
        callback=_gateway_url,
        help="Gateway URL (http or https).",
    )(fn)


def _bad_response(out: OutputContext, message: str, code: int, data: object) -> NoReturn:
    """Exit 1 for an answer that is not the expected one."""
    if out.json and out.legacy_json:
        out.emit(data, exit_code=EXIT_ERROR)
    out.error(
        f"{message}: {data}",
        code="GATEWAY_ERROR",
        details={"status_code": code, "response": data},
    )


def _make_request(
    url: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    token: str | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, Any] | str]:
    """Helper to execute HTTP requests against the gateway."""
    data = json.dumps(body).encode("utf-8") if body else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
            status_code = resp.status
            raw_text = resp.read().decode("utf-8")
            try:
                return status_code, json.loads(raw_text)
            except json.JSONDecodeError:
                return status_code, raw_text
    except urllib.error.HTTPError as err:
        err_text = err.read().decode("utf-8")
        try:
            return err.code, json.loads(err_text)
        except Exception:
            return err.code, err_text
    except Exception as exc:
        raise RuntimeError(f"Connection to gateway failed: {exc}") from exc


@click.group(name="gateway")
def gateway_cmd() -> None:
    """Manage the OpenAI-compatible and REST API Runtime Gateway."""


@gateway_cmd.command("serve")
@click.option("--host", "-h", default="127.0.0.1", help="Host address to bind.")
@click.option("--port", "-p", default=8080, type=int, help="Port number to bind.")
@click.option("--token", "-t", default=None, help="Bearer token for API authentication.")
@click.option("--cors", default=None, help="Allowed CORS origin header.")
@click.option(
    "--default-persona",
    default="sakthai",
    shell_complete=complete_persona,
    help="Default persona for unrouted chat requests.",
)
@passthrough_options
def serve_cmd(
    host: str,
    port: int,
    token: str | None,
    cors: str | None,
    default_persona: str,
    out: OutputContext,
) -> None:
    """Start the live Runtime Gateway HTTP server."""
    cfg = resolve_gateway_config(
        host=host,
        port=port,
        bearer_token=token,
        cors_origin=cors,
        default_persona=default_persona,
    )
    server = sys.modules[__name__].RuntimeGatewayServer(config=cfg)

    if not out.quiet:
        click.echo(f"🚀 Launching SakThai Runtime Gateway on http://{cfg.host}:{cfg.port}")
        click.echo(f"  Default Persona: {cfg.default_persona}")
        if cfg.bearer_token:
            click.echo("  Authentication:  Enabled (Bearer Token)")
        else:
            click.echo(
                "  Authentication:  NO TOKEN CONFIGURED — every request except /health "
                "will be refused (401).\n"
                "                   Pass --token, set SAKTHAI_GATEWAY_TOKEN, or run "
                "`sakthai web setup`."
            )
        click.echo("Press Ctrl+C to stop.\n")

    try:
        server.start(background=False)
    except KeyboardInterrupt:
        if not out.quiet:
            click.echo("\nStopping Runtime Gateway...")
        server.shutdown()
        if not out.quiet:
            click.echo("✓ Runtime Gateway stopped cleanly.")


@gateway_cmd.command("status")
@_client_options
@output_options
def status_cmd(url: str, token: str | None, out: OutputContext) -> None:
    """Check the health and operational status of a Runtime Gateway."""
    try:
        code, data = _make_request(f"{url}/health", token=token)
    except Exception as exc:
        out.error(f"Failed to reach Gateway at {url}: {exc}", code="GATEWAY_UNREACHABLE", exc=exc)

    if code != 200 or not isinstance(data, dict):
        _bad_response(out, f"Gateway returned status {code}", code, data)

    def _render() -> None:
        click.echo(f"✓ Gateway Status:    {data.get('status', 'ok').upper()}")
        click.echo(f"  Version:           {data.get('version')}")
        click.echo(f"  Uptime:            {data.get('uptime_seconds')}s")
        click.echo(f"  Active Personas:   {', '.join(data.get('personas', []))}")
        click.echo(f"  Available Models:  {data.get('models_count')}")
        click.echo(f"  Registered Tools:  {data.get('tools_count')}")

    out.emit(data, text_fn=_render)


@gateway_cmd.command("models")
@_client_options
@output_options
def models_cmd(url: str, token: str | None, out: OutputContext) -> None:
    """List models and personas served by the Runtime Gateway."""
    try:
        code, data = _make_request(f"{url}/v1/models", token=token)
    except Exception as exc:
        out.error(f"Error querying Gateway: {exc}", code="GATEWAY_UNREACHABLE", exc=exc)

    if code != 200 or not isinstance(data, dict) or "data" not in data:
        _bad_response(out, f"Failed to retrieve models (status {code})", code, data)
    models_list = data["data"]

    def _render() -> None:
        click.echo(f"Models served by Gateway at {redact_secrets(url)} ({len(models_list)}):")
        for m in models_list:
            m_id = m.get("id")
            desc = m.get("description", "")
            owner = m.get("owned_by", "")
            click.echo(f"  • {m_id:<32} ({owner}) - {desc}")

    out.emit(data, text_fn=_render)


def _stream_deltas(url: str, body: dict[str, Any], token: str | None) -> Iterator[str]:
    """POST a streaming chat request and yield the reply's text as it arrives."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=30.0) as resp:  # nosec B310
        for line in resp:
            decoded = line.decode("utf-8").strip()
            if not decoded.startswith("data: "):
                continue
            payload = decoded[6:].strip()
            if payload == "[DONE]":
                break
            try:
                choices = json.loads(payload).get("choices", [])
            except json.JSONDecodeError:
                continue
            content = choices[0].get("delta", {}).get("content", "") if choices else ""
            if content:
                yield content


@gateway_cmd.command("chat")
@click.argument("prompt", type=str)
@_client_options
@click.option("--model", "-m", default="sakthai", help="Target model or persona name.")
@click.option("--stream", "-s", is_flag=True, help="Stream response tokens.")
@output_options
def chat_cmd(
    prompt: str, url: str, token: str | None, model: str, stream: bool, out: OutputContext
) -> None:
    """Send a chat completion request to the Runtime Gateway."""
    if out.json and stream:
        raise click.UsageError("--json cannot be used with --stream.")
    endpoint = f"{url}/v1/chat/completions"
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": stream,
    }

    if stream:
        try:
            for content in _stream_deltas(endpoint, body, token):
                sys.stdout.write(content)
                sys.stdout.flush()
        except Exception as exc:
            click.echo(err=True)  # the reply may have stopped in the middle of a line
            refused = isinstance(exc, urllib.error.HTTPError)
            out.error(
                f"Streaming error: {exc}",
                code="GATEWAY_ERROR" if refused else "GATEWAY_UNREACHABLE",
                exc=exc,
            )
        click.echo()
        return

    try:
        code, data = _make_request(endpoint, method="POST", body=body, token=token)
    except Exception as exc:
        out.error(f"Error communicating with Gateway: {exc}", code="GATEWAY_UNREACHABLE", exc=exc)
    if code != 200 or not isinstance(data, dict):
        _bad_response(out, f"Request failed (status {code})", code, data)
    if out.json:
        out.emit(data)
        return
    # Printed with --quiet too: the reply is the result, not a banner.
    choices = data.get("choices", [])
    if choices and "message" in choices[0]:
        click.echo(choices[0]["message"].get("content", ""))
    else:
        click.echo(json.dumps(data, indent=2))


@gateway_cmd.command("bench")
@click.option("--concurrency", "-c", default=10, type=int, help="Number of concurrent workers.")
@click.option("--requests", "-n", default=50, type=int, help="Total benchmark requests.")
@click.option(
    "--persona",
    "-p",
    default="sakjules",
    shell_complete=complete_persona,
    help="Target persona to benchmark.",
)
@click.option("--stream/--no-stream", default=True, help="Benchmark streaming SSE vs buffered.")
@output_options
def bench_cmd(
    concurrency: int,
    requests: int,
    persona: str,
    stream: bool,
    out: OutputContext,
) -> None:
    """Run high-concurrency performance and TTFT benchmarks against the Gateway."""
    from ..gateway.bench import run_gateway_benchmark

    result = run_gateway_benchmark(
        concurrency=concurrency,
        num_requests=requests,
        persona=persona,
        stream=stream,
    )

    def _render() -> None:
        lat = result["latency_ms"]
        ttft = result["ttft_ms"]
        click.echo(
            f"⚡ SakThai Gateway Benchmark ({result['requests']} reqs @ {result['concurrency']} workers)"
        )
        click.echo(f"  • Persona      : {result['persona']} (stream={result['stream']})")
        click.echo(
            f"  • Throughput   : {result['requests_per_sec']} req/s | {result['tokens_per_sec']} tok/s"
        )
        click.echo(
            f"  • Latency (ms) : avg={lat['avg']} | p50={lat['p50']} | p95={lat['p95']} | p99={lat['p99']}"
        )
        click.echo(
            f"  • TTFT (ms)    : avg={ttft['avg']} | p50={ttft['p50']} | p95={ttft['p95']} | p99={ttft['p99']}"
        )
        click.echo(f"  • Errors       : {result['errors']}")

    exit_code = EXIT_OK if result.get("ok", True) else EXIT_ERROR
    out.emit(result, text_fn=_render, exit_code=exit_code)
