# Gateway Latency & MCP Gateway Audit — 2026-12-13

Point-in-time audit of the two "gateway" surfaces in `beer-sakthai/Sak`, run
after a report that the gateway was slow. Evidence: a local harness that runs
the real `sak-mcp-gateway` application with its Entra JWKS URL pointed at a
controlled endpoint, live probes against the running Sak gateway on `:8080`,
and the service's own test suite.

- Audited `main` at `db82320` (plus the unpushed `a2c6fe6` on the working tree).
- Harness: `/tmp/opencode/gwbench/` (throwaway, not committed).
- Audited surfaces: `services/sak-mcp-gateway/` (FastAPI MCP, `:8000`) and
  `personas/sakthai/gateway/` (Sak runtime gateway, `:8080`).

## Scope

- Request-path latency of the Sak MCP Gateway, including the Entra JWT
  validation path.
- Concurrency behaviour of both gateways under load.
- Live configuration state of the running gateway on this host.
- Test coverage of the latency-critical code.
- Deployment wiring: env config, health checks, watchdogs.

## Summary

| # | Finding | Severity | Status |
| --- | --- | --- | --- |
| 1 | JWKS fetch blocks the event loop — unrelated requests stall by the full fetch time | **High** | confirmed by measurement |
| 2 | Live Sak gateway on `:8080` is fail-closed: every API call returns 401 | **High** | confirmed on the running host |
| 3 | Watchdog only probes `/health`, so a 401-serving gateway reports "healthy" | **High** | confirmed |
| 4 | `pyjwt[crypto]>=2.9.0` floor allows a build without JWKS-refresh cooldown | Medium | lock is safe, floor is not |
| 5 | Work IQ leg is documented but never wired into the runtime | Medium | confirmed |
| 6 | `WorkIQClient` opens a new `httpx.AsyncClient` per call (no pooling) | Medium | confirmed |
| 7 | Silent misconfiguration: gateway boots "healthy" with placeholder audience | Medium | confirmed |
| 8 | The production JWT path (`auth.py:44-60`) has no test coverage | Medium | confirmed |
| 9 | Unbounded request body, no container memory limit | Low–Medium | confirmed |
| 10 | CI tests Python 3.11; the image runs Python 3.15 | Low | confirmed |

## Findings

### 1. A slow JWKS fetch blocks every concurrent request (High)

`EntraJWTValidator.validate_token()` calls `PyJWKClient.get_signing_key_from_jwt()`,
a **synchronous** network fetch to `login.microsoftonline.com`, and it is
invoked from an `async def` dependency (`gateway.py:26-45`). The call runs on
the event loop thread, so the loop is blocked for the entire round trip.

Measured with a 3 s JWKS endpoint (`JWKS_DELAY=3`):

```
baseline /health:                median     4.7 ms  max    19.9 ms
authenticated call:               3039.0 ms (JWKS fetch)
 /health during the fetch:       median     8.3 ms  max  2995.5 ms  (n=8)
   sample: [9, 8, 8, 6, 4, 2996, 18, 8]
```

An unrelated `/health` request that happened to land during the fetch took
**2996 ms instead of 4 ms — a 758x spike**. With `Dockerfile`'s
`CMD ["uvicorn", "sak_mcp_gateway.gateway:app", ...]` (one worker, one event
loop), every user request queues behind the fetch.

The ceiling is worse than 3 s: `PyJWKClient`'s default `timeout=30` applies to
the JWKS fetch, so a blackholed `login.microsoftonline.com` — a realistic
failure mode on a phone-hosted, mobile-networked host — stalls **every**
request for up to 30 s.

Amplifiers:

- The JWK set cache lives for 300 s (`lifespan=300`), so every 5 minutes the
  first request pays the full round trip and blocks the loop.
- A cold container has an empty cache: the first M365 request pays it too.
- `PyJWKClient` also holds a `threading.Lock` during the fetch, so even with
  multiple workers the fetch serialises.

**Fix (in order of value):**

1. Run the validation in a thread (`await anyio.to_thread.run_sync(...)`) or
   use an async JWKS client, so the loop is never blocked.
2. Give the JWKS client an explicit, short timeout
   (`PyJWKClient(url, timeout=2.0, lifespan=300, cooldown_duration=30)`) so a
   hung IdP cannot hold the loop for 30 s.
3. Cache the validated-key set in-process with an explicit TTL and refresh it
   in the background.

### 2. The live gateway on `:8080` serves 401 for every API call (High)

`services/sak-mcp-gateway` is not the only "gateway" here. The **Sak runtime
gateway** (`scripts/serve_gateway.py`, `personas/sakthai/gateway/server.py`) is
running right now:

```
$ curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/health
200
$ curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/v1/personas
401
```

Every endpoint except `/health` returns 401, because **no bearer token is
configured**. `resolve_gateway_config` looks in three places — `--token`, then
`SAKTHAI_GATEWAY_BEARER_TOKEN` / `SAKTHAI_GATEWAY_TOKEN`, then a `web_auth`
fact named `bearer_token` in the memory store — and finds nothing:

```
$ tr '\0' '\n' < /proc/8842/environ | grep -i token     # (no output)
$ sqlite3 ~/.sakthai/memory.db "select kind,key from facts where kind='web_auth'"
(no rows)
```

`server.py:98-103` fails closed on a missing token, so only `/health` is
served. A client (dashboard, M365 Copilot, mobile app) that polls `/v1/*` sees
nothing but 401s and retries them — which reads exactly like "the gateway is
slow".

### 3. The watchdog cannot see failure #2 (High)

`scripts/gateway_watchdog.sh` (added by `a2c6fe6`, scheduled every 10 minutes
as the `sakthai-gateway-watchdog` automation) probes **only** `/health`:

```sh
GATEWAY_PORT="${GATEWAY_PORT:-8080}"
HEALTH_URL="http://${GATEWAY_HOST}:${GATEWAY_PORT}/health"
if curl -fsS --max-time 8 "$HEALTH_URL" >/dev/null 2>&1; then
```

`/health` is unauthenticated and returns 200, so the watchdog reports
"healthy" while the entire API is 401. The watchdog also never checks the
**MCP** gateway (`:8000`) at all — it only knows about `:8080`.

**Fix:** the watchdog should assert an *authenticated* endpoint, not just
`/health`; `/health` should expose a `auth_configured: bool` flag; and a second
probe target should cover `sak-mcp-gateway:8000/health`.

### 4. `pyjwt[crypto]>=2.9.0` floor permits an un-mitigated build (Medium)

`services/sak-mcp-gateway/pyproject.toml` requires `pyjwt[crypto]>=2.9.0`.
PyJWT added `cooldown_duration` (default 30 s) in **2.10**: before it, an
unknown-`kid` bearer token forced a JWKS re-fetch **on every request**. An
unauthenticated caller could therefore amplify each request into an outbound
call to Microsoft.

The lock file pins `pyjwt==2.15.1`, so the shipped image is safe today. The
floor is what makes it a latent risk — `uv lock --upgrade` or a base-image
rebuild could resolve to 2.9.x.

**Fix:** raise the floor to `pyjwt[crypto]>=2.10`.

### 5. The Work IQ leg is documented but not implemented (Medium)

`README.md` draws an "Outbound Work IQ Leg" from the gateway to
`https://api.workiq.microsoft.com/mcp`. In the code, `WorkIQClient` is
imported **only by its own test file**:

```
$ grep -rn "WorkIQClient" src/ tests/
src/sak_mcp_gateway/config.py:19:    work_iq_endpoint: str = "https://api.workiq.microsoft.com/mcp"
src/sak_mcp_gateway/config.py:37:    work_iq_endpoint=os.environ.get(
tests/test_work_iq_client.py:7:from sak_mcp_gateway.work_iq_client import WorkIQClient, ...
```

`gateway.py` never touches it and `config.work_iq_endpoint` is parsed but never
consumed. The MCP plugin manifests point at the placeholder
`https://YOUR_DOMAIN.example`. The two exposed tools (`sak_health_status`,
`sak_family_catalog`) are static dicts, so the gateway currently does no
upstream work at all.

### 6. `WorkIQClient` opens a new HTTP client per call (Medium)

`work_iq_client.py:74-78` constructs `httpx.AsyncClient(timeout=self.timeout)`
per `retrieve()` call — no connection pooling, a fresh TLS handshake every
time, 30 s timeout, no retry. Once the leg is actually wired (finding 5), this
becomes the next latency source.

### 7. Silent misconfiguration: "healthy" but unusable (Medium)

`GatewayConfig.from_env()` falls back to `entra_audience="api://YOUR_DOMAIN.example"`,
`public_host="YOUR_DOMAIN.example"` and `ENTRA_TENANT_ID="common"`. With no
`.env` present (only `.env.example`), the container starts, `/health` returns
`healthy`, and every real Entra token is then rejected by the audience check —
so the service looks alive and rejects everything.

**Fix:** fail fast at startup when `SAK_MCP_ENV=production` and the audience /
public host are still the placeholders.

### 8. The production JWT path has no test coverage (Medium)

```
Name                                    Stmts   Miss Branch BrPart  Cover   Missing
src/sak_mcp_gateway/auth.py                42     11     10      2    71%   27-29, 44-60, 65
src/sak_mcp_gateway/gateway.py             56      5     12      1    91%   36-37, 55-56, 70
src/sak_mcp_gateway/tools.py               23      0     10      0   100%
src/sak_mcp_gateway/work_iq_client.py      42      3     12      2    91%   41->43, 78-79, 87
TOTAL                                     186     19     46      5    89%
```

`auth.py:44-60` — the real signature-verification branch — is **entirely
untested**; only the `MOCK_AUTH` branch is. The code that causes the stall in
finding 1 is exactly the code with no tests. The 85 % floor for this subproject
is met partly because the critical path is unexercised. Service suite: 27
passed, 88.79 % coverage.

### 9. Unbounded request body and no container memory limit (Low–Medium)

`gateway.py:56` does `body = await request.json()` with no size cap, and
`docker-compose.yml` sets `read_only`, `cap_drop: ALL` and a 64 MB tmpfs, but
no `mem_limit` or `cpus`. On a host with ~7 GB of shared RAM, one oversized
POST can push the container into the OOM path.

### 10. Tested runtime is not the shipped runtime (Low)

CI (`subprojects.yml`) sets up **Python 3.11** for this subproject; the
`Dockerfile` runs `python:3.15-slim`. `pyproject.toml` allows `>=3.11`, so
nothing stops a 3.12–3.15 regression from shipping.

## Measured baseline (this host)

| Surface | Probe | Result |
| --- | --- | --- |
| Sak gateway `:8080` | `GET /health` | 200, 7.8–8.0 ms, uptime 1863 s, 12 models, 35 tools |
| Sak gateway `:8080` | `GET /v1/*` (all) | 401 — no token configured (finding 2) |
| MCP gateway `:8000` | not running | no listener on 8000/443/80 |
| MCP gateway (harness) | `GET /health` | 4.6 ms median |
| MCP gateway (harness) | `POST /mcp` cold JWKS | 3050 ms (3 s fetch) |
| MCP gateway (harness) | `POST /mcp` warm JWKS | 9.1 ms |
| MCP gateway (harness) | `POST /mcp` tools/call | 9.0 ms |

## Recommended order

1. Move JWKS validation off the event loop and set an explicit short timeout
   (finding 1) — this is the actual "slow".
2. Configure a bearer token for the Sak gateway, or make the missing token
   visible in `/health` (finding 2).
3. Make the watchdog assert an authenticated endpoint and cover `:8000` (finding 3).
4. Raise the `pyjwt` floor to `>=2.10` (finding 4).
5. Add tests for `auth.py:44-60` and raise this subproject's coverage floor
   (finding 8).
6. Decide whether the Work IQ leg is in scope; if yes, wire it and pool the
   HTTP client; if no, say so in the README (findings 5, 6).
7. Fail fast on placeholder production config, cap the request body, set
   `mem_limit`, align the CI Python version with the image (findings 7, 9, 10).

## What was not checked

- The M365 Copilot plugin path end-to-end (needs a real tenant, Entra app and
  the `YOUR_DOMAIN.example` host replaced).
- Work IQ live behaviour — the client is not wired into the request path
  (finding 5), so there is nothing to measure.
- The `:8080` authenticated endpoints — unreachable while the gateway is
  fail-closed (finding 2), so their latency is unmeasured.
- Whether the reported slowness came from the MCP gateway, the Sak gateway, or
  an upstream model provider. Findings 1–3 are the mechanisms that could
  produce it locally; the provider path was not measured.
