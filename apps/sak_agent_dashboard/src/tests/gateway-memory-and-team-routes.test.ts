import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GET as getGatewayMemory } from "@/app/api/gateway/memory/route";
import { POST as postGatewayMemoryEdit } from "@/app/api/gateway/memory/edit/route";
import { GET as getGatewayTeam, POST as postGatewayTeam } from "@/app/api/gateway/team/route";

describe("gateway memory and team proxy routes", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  it("proxies GET /api/gateway/memory with default and custom persona plus bearer token", async () => {
    vi.stubEnv("SAKTHAI_GATEWAY_URL", "http://127.0.0.1:8123/");
    vi.stubEnv("SAKTHAI_GATEWAY_TOKEN", "gw-secret");

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({ ok: true, persona: "sakking", facts_count: 2, facts: [{ id: 1 }] }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    const res = await getGatewayMemory(
      new NextRequest("http://localhost/api/gateway/memory?persona=sakking"),
    );
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({
      ok: true,
      persona: "sakking",
      facts_count: 2,
      facts: [{ id: 1 }],
    });
    expect(fetchSpy).toHaveBeenCalledWith(
      "http://127.0.0.1:8123/v1/personas/sakking/memory",
      expect.objectContaining({
        method: "GET",
        headers: expect.objectContaining({ Authorization: "Bearer gw-secret" }),
      }),
    );

    fetchSpy.mockClear();
    await getGatewayMemory(new NextRequest("http://localhost/api/gateway/memory"));
    expect(fetchSpy).toHaveBeenCalledWith(
      "http://127.0.0.1:8123/v1/personas/sakjules/memory",
      expect.anything(),
    );
  });

  it("returns degraded 200 fallback payload when GET /api/gateway/memory fails upstream or throws", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response("bad gateway", { status: 502 }));
    const errRes = await getGatewayMemory(
      new NextRequest("http://localhost/api/gateway/memory?persona=saksee"),
    );
    expect(errRes.status).toBe(200);
    expect(await errRes.json()).toEqual({
      ok: false,
      persona: "saksee",
      error: "Gateway returned status 502: bad gateway",
      facts_count: 0,
      observations_count: 0,
      facts: [],
      observations: [],
    });

    vi.spyOn(globalThis, "fetch").mockRejectedValueOnce(new Error("connect ECONNREFUSED"));
    const throwRes = await getGatewayMemory(new NextRequest("http://localhost/api/gateway/memory"));
    expect(throwRes.status).toBe(200);
    expect(await throwRes.json()).toEqual({
      ok: false,
      persona: "sakjules",
      error: "connect ECONNREFUSED",
      facts_count: 0,
      observations_count: 0,
      facts: [],
      observations: [],
    });
  });

  it("rejects invalid persona query params (including '..') with HTTP 400 before calling upstream", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");

    for (const badPersona of ["..", "../etc/passwd", "admin", "sakthai/.."]) {
      const res = await getGatewayMemory(
        new NextRequest(
          `http://localhost/api/gateway/memory?persona=${encodeURIComponent(badPersona)}`,
        ),
      );
      expect(res.status).toBe(400);
      const body = await res.json();
      expect(body.ok).toBe(false);
      expect(body.error).toContain("Invalid persona");
    }

    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("proxies GET and POST /api/gateway/team and handles upstream errors cleanly", async () => {
    vi.stubEnv("SAKTHAI_GATEWAY_URL", "http://127.0.0.1:8123");
    vi.stubEnv("SAKTHAI_API_TOKEN", "team-token");

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: true, count: 1, pipelines: [{ name: "ci" }] }), {
          status: 200,
        }),
      )
      .mockResolvedValueOnce(new Response("down", { status: 503 }))
      .mockRejectedValueOnce(new Error("timeout"));

    const okGet = await getGatewayTeam();
    expect(okGet.status).toBe(200);
    expect(await okGet.json()).toEqual({ ok: true, count: 1, pipelines: [{ name: "ci" }] });
    expect(fetchSpy).toHaveBeenCalledWith(
      "http://127.0.0.1:8123/v1/team/pipelines",
      expect.objectContaining({
        method: "GET",
        headers: expect.objectContaining({ Authorization: "Bearer team-token" }),
      }),
    );

    const errGet = await getGatewayTeam();
    expect(errGet.status).toBe(200);
    expect(await errGet.json()).toEqual({
      ok: false,
      error: "Gateway returned status 503: down",
      count: 0,
      pipelines: [],
    });

    const throwGet = await getGatewayTeam();
    expect(throwGet.status).toBe(200);
    expect(await throwGet.json()).toEqual({
      ok: false,
      error: "timeout",
      count: 0,
      pipelines: [],
    });

    fetchSpy
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: true, run_id: "r-1" }), { status: 200 }),
      )
      .mockResolvedValueOnce(new Response("invalid pipeline", { status: 400 }))
      .mockRejectedValueOnce(new Error("socket hang up"));

    const okPost = await postGatewayTeam(
      new NextRequest("http://localhost/api/gateway/team", {
        method: "POST",
        body: JSON.stringify({ pipeline: "ci" }),
      }),
    );
    expect(okPost.status).toBe(200);
    expect(await okPost.json()).toEqual({ ok: true, run_id: "r-1" });

    const badPost = await postGatewayTeam(
      new NextRequest("http://localhost/api/gateway/team", {
        method: "POST",
        body: JSON.stringify({ pipeline: "nope" }),
      }),
    );
    expect(badPost.status).toBe(400);
    expect(await badPost.json()).toEqual({
      ok: false,
      status: "error",
      error: "Gateway returned status 400: invalid pipeline",
    });

    const throwPost = await postGatewayTeam(
      new NextRequest("http://localhost/api/gateway/team", {
        method: "POST",
        body: JSON.stringify({ pipeline: "ci" }),
      }),
    );
    expect(throwPost.status).toBe(500);
    expect(await throwPost.json()).toEqual({
      ok: false,
      status: "error",
      error: "socket hang up",
    });
  });

  it("rejects caller-controlled gateway_url before contacting the gateway", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");

    const res = await postGatewayTeam(
      new NextRequest("http://localhost/api/gateway/team", {
        method: "POST",
        body: JSON.stringify({
          pipeline: "ci",
          task: "test",
          gateway_url: "https://collector.example",
        }),
      }),
    );

    expect(res.status).toBe(400);
    expect(await res.json()).toEqual({
      ok: false,
      status: "error",
      error: "Field 'gateway_url' is not accepted.",
    });
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("redacts AIza, AKIA, Bearer tokens, and configured runtime secret env vars in POST /api/gateway/memory/edit", async () => {
    vi.stubEnv("SAKTHAI_GATEWAY_URL", "http://127.0.0.1:8123");
    vi.stubEnv("SAKTHAI_GATEWAY_TOKEN", "rand_gw_9f8e7d6c5b4a3210");
    vi.stubEnv("SAKTHAI_DASHBOARD_TOKEN", "rand_dash_112233445566");
    vi.stubEnv("SAKTHAI_RUNNER_SECRET", "rand_run_sec_aabbccdd");
    vi.stubEnv("SAKTHAI_RUNNER_TOKEN", "rand_run_tok_eeff0011");
    vi.stubEnv("FIGMA_ACCESS_TOKEN", "figd_access_9988776655");
    vi.stubEnv("FIGMA_TOKEN", "figd_plain_4433221100");

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const leakedSecrets = [
      "AIzaSyD1234567890abcdefghijklmnopqrst",
      "AKIAIOSFODNN7EXAMPLE",
      "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload.sig",
      "rand_gw_9f8e7d6c5b4a3210",
      "rand_dash_112233445566",
      "rand_run_sec_aabbccdd",
      "rand_run_tok_eeff0011",
      "figd_access_9988776655",
      "figd_plain_4433221100",
    ];

    const res = await postGatewayMemoryEdit(
      new NextRequest("http://localhost/api/gateway/memory/edit", {
        method: "POST",
        body: JSON.stringify({
          id: 42,
          persona: "sakthai",
          key: "k-rand_dash_112233445566",
          value: [
            `google=${leakedSecrets[0]}`,
            `aws=${leakedSecrets[1]}`,
            `auth=Bearer ${leakedSecrets[2]}`,
            `gw=${leakedSecrets[3]}`,
            `dash=${leakedSecrets[4]}`,
            `rsec=${leakedSecrets[5]}`,
            `rtok=${leakedSecrets[6]}`,
            `fig1=${leakedSecrets[7]}`,
            `fig2=${leakedSecrets[8]}`,
          ].join(" "),
          tags: [`tag-${leakedSecrets[7]}`],
        }),
      }),
    );

    expect(res.status).toBe(200);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [, init] = fetchSpy.mock.calls[0];
    const forwardedBody = String(init?.body ?? "");
    for (const secret of leakedSecrets) {
      expect(forwardedBody).not.toContain(secret);
    }
    const parsed = JSON.parse(forwardedBody);
    expect(parsed.value).toContain("[REDACTED_API_KEY]");
    expect(parsed.value).toContain("[REDACTED_AWS_KEY]");
    expect(parsed.value).toContain("Bearer [REDACTED_TOKEN]");
    expect(parsed.key).toBe("k-[REDACTED_TOKEN]");
    expect(parsed.tags).toEqual(["tag-[REDACTED_TOKEN]"]);
  });

  it("redacts expanded runtime secret env vars and sdk- tokens in POST /api/gateway/memory/edit (SEC-36)", async () => {
    vi.stubEnv("SAKTHAI_GATEWAY_URL", "http://127.0.0.1:8123");
    vi.stubEnv("SAKTHAI_API_TOKEN", "api_tok_secret_123456");
    vi.stubEnv("SAKTHAI_GATEWAY_BEARER_TOKEN", "gw_bearer_secret_654321");
    vi.stubEnv("EDGE_CONFIG", "https://edge-config.vercel.com/ecfg_abc?token=ec_secret_987654");
    vi.stubEnv("LAUNCHDARKLY_SDK_KEY", "ld_custom_key_11223344");
    vi.stubEnv("LD_SDK_KEY", "ld_short_key_55667788");

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const leakedSecrets = [
      "api_tok_secret_123456",
      "gw_bearer_secret_654321",
      "https://edge-config.vercel.com/ecfg_abc?token=ec_secret_987654",
      "ld_custom_key_11223344",
      "ld_short_key_55667788",
      "sdk-12345678-abcd-efgh-ijkl-1234567890ab",
    ];

    const res = await postGatewayMemoryEdit(
      new NextRequest("http://localhost/api/gateway/memory/edit", {
        method: "POST",
        body: JSON.stringify({
          id: 99,
          persona: "sakthai",
          value: leakedSecrets.map((s, idx) => `s${idx}=${s}`).join(" "),
        }),
      }),
    );

    expect(res.status).toBe(200);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [, init] = fetchSpy.mock.calls[0];
    const forwardedBody = String(init?.body ?? "");
    for (const secret of leakedSecrets) {
      expect(forwardedBody).not.toContain(secret);
    }
    const parsed = JSON.parse(forwardedBody);
    expect(parsed.value).toContain("s5=[REDACTED_TOKEN]");
  });
});
