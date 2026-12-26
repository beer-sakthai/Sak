import { readFileSync } from "node:fs";
import path from "node:path";
import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { config, middleware, timingSafeEqual } from "@/middleware";

const TOKEN = "dash-token-0123456789";

function request(
  path: string,
  init: {
    method?: string;
    authorization?: string;
    cookie?: string;
    origin?: string;
    secFetchSite?: string;
  } = {},
) {
  const headers: Record<string, string> = {};
  if (init.authorization !== undefined) headers.authorization = init.authorization;
  if (init.cookie !== undefined) headers.cookie = init.cookie;
  if (init.origin !== undefined) headers.origin = init.origin;
  if (init.secFetchSite !== undefined) headers["sec-fetch-site"] = init.secFetchSite;
  return new NextRequest(`http://localhost${path}`, { method: init.method ?? "GET", headers });
}

// NextResponse.next() marks the response so Next.js continues to the route.
function passedThrough(res: Response): boolean {
  return res.headers.get("x-middleware-next") === "1";
}

describe("dashboard API middleware", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("applies to every /api route", () => {
    expect(config.matcher).toEqual(["/api/:path*"]);
  });

  it("lets /api/health through without a token, even when none is configured", () => {
    vi.stubEnv("SAKTHAI_DASHBOARD_TOKEN", "");
    expect(passedThrough(middleware(request("/api/health")))).toBe(true);
  });

  it("does not extend the health exemption to look-alike paths", async () => {
    vi.stubEnv("SAKTHAI_DASHBOARD_TOKEN", TOKEN);
    for (const path of ["/api/health-check", "/api/health/details", "/api/healthz"]) {
      const res = middleware(request(path));
      expect(res.status, path).toBe(401);
    }
  });

  it.each([["unset", undefined], ["empty", ""], ["blank", "   "]])(
    "fails closed with 503 when the token is %s",
    async (_label, value) => {
      if (value === undefined) vi.stubEnv("SAKTHAI_DASHBOARD_TOKEN", undefined as unknown as string);
      else vi.stubEnv("SAKTHAI_DASHBOARD_TOKEN", value);
      const res = middleware(request("/api/memory", { authorization: `Bearer ${TOKEN}` }));
      expect(res.status).toBe(503);
      expect(passedThrough(res)).toBe(false);
      expect(await res.json()).toEqual({
        ok: false,
        error: "Dashboard authentication is not configured.",
      });
    },
  );

  it.each([
    ["Bearer header", { authorization: `Bearer ${TOKEN}` }],
    ["lower-case scheme and padding", { authorization: `bearer   ${TOKEN}  ` }],
    ["cookie", { cookie: `sakthai_dashboard_token=${TOKEN}` }],
    ["cookie among others", { cookie: `theme=dark; sakthai_dashboard_token=${TOKEN}; a=b` }],
  ])("accepts the token via %s", (_label, init) => {
    vi.stubEnv("SAKTHAI_DASHBOARD_TOKEN", TOKEN);
    expect(passedThrough(middleware(request("/api/memory", init)))).toBe(true);
  });

  it("trims whitespace around the configured token", () => {
    vi.stubEnv("SAKTHAI_DASHBOARD_TOKEN", `  ${TOKEN}\n`);
    const res = middleware(request("/api/memory", { authorization: `Bearer ${TOKEN}` }));
    expect(passedThrough(res)).toBe(true);
  });

  it.each([
    ["no credentials", {}],
    ["wrong token", { authorization: "Bearer not-the-token" }],
    ["token prefix", { authorization: `Bearer ${TOKEN.slice(0, -1)}` }],
    ["token with suffix", { authorization: `Bearer ${TOKEN}x` }],
    ["different case", { authorization: `Bearer ${TOKEN.toUpperCase()}` }],
    ["empty bearer", { authorization: "Bearer " }],
    ["bare token, no scheme", { authorization: TOKEN }],
    ["other scheme", { authorization: `Basic ${TOKEN}` }],
    ["cookie under another name", { cookie: `sakthai_token=${TOKEN}` }],
    ["wrong cookie value", { cookie: "sakthai_dashboard_token=nope" }],
  ])("rejects %s with 401", async (_label, init) => {
    vi.stubEnv("SAKTHAI_DASHBOARD_TOKEN", TOKEN);
    const res = middleware(request("/api/memory", init));
    expect(res.status).toBe(401);
    expect(passedThrough(res)).toBe(false);
    expect(await res.json()).toEqual({ ok: false, error: "Unauthorized" });
  });

  it.each([
    [
      "POST with cross-origin Origin header",
      {
        method: "POST",
        cookie: `sakthai_dashboard_token=${TOKEN}`,
        origin: "https://evil.example",
      },
    ],
    [
      "DELETE with cross-origin Origin header",
      {
        method: "DELETE",
        cookie: `sakthai_dashboard_token=${TOKEN}`,
        origin: "https://evil.example",
      },
    ],
    [
      "POST with Sec-Fetch-Site: cross-site",
      {
        method: "POST",
        cookie: `sakthai_dashboard_token=${TOKEN}`,
        secFetchSite: "cross-site",
      },
    ],
    [
      "PATCH with Sec-Fetch-Site: same-site",
      {
        method: "PATCH",
        cookie: `sakthai_dashboard_token=${TOKEN}`,
        secFetchSite: "same-site",
      },
    ],
    [
      "POST with neither Origin nor Sec-Fetch-Site (SEC-32 fail-closed)",
      {
        method: "POST",
        cookie: `sakthai_dashboard_token=${TOKEN}`,
      },
    ],
    [
      "DELETE with neither Origin nor Sec-Fetch-Site (SEC-32 fail-closed)",
      {
        method: "DELETE",
        cookie: `sakthai_dashboard_token=${TOKEN}`,
      },
    ],
    [
      "POST with cross-origin Origin despite Sec-Fetch-Site: same-origin",
      {
        method: "POST",
        cookie: `sakthai_dashboard_token=${TOKEN}`,
        origin: "https://evil.example",
        secFetchSite: "same-origin",
      },
    ],
    [
      "POST with same-origin Origin despite Sec-Fetch-Site: cross-site",
      {
        method: "POST",
        cookie: `sakthai_dashboard_token=${TOKEN}`,
        origin: "http://localhost",
        secFetchSite: "cross-site",
      },
    ],
  ])("rejects cookie-authenticated %s with 403", async (_label, init) => {
    vi.stubEnv("SAKTHAI_DASHBOARD_TOKEN", TOKEN);
    const res = middleware(request("/api/workflows", init));
    expect(res.status).toBe(403);
    expect(passedThrough(res)).toBe(false);
    expect(await res.json()).toEqual({
      ok: false,
      error: "Forbidden: cross-origin mutation",
    });
  });

  it("allows same-origin cookie mutations, safe GET with cross-origin, and Bearer mutations", () => {
    vi.stubEnv("SAKTHAI_DASHBOARD_TOKEN", TOKEN);
    expect(
      passedThrough(
        middleware(
          request("/api/workflows", {
            method: "POST",
            cookie: `sakthai_dashboard_token=${TOKEN}`,
            origin: "http://localhost",
            secFetchSite: "same-origin",
          }),
        ),
      ),
    ).toBe(true);

    expect(
      passedThrough(
        middleware(
          request("/api/workflows", {
            method: "POST",
            cookie: `sakthai_dashboard_token=${TOKEN}`,
            origin: "http://localhost",
          }),
        ),
      ),
    ).toBe(true);

    expect(
      passedThrough(
        middleware(
          request("/api/workflows", {
            method: "POST",
            cookie: `sakthai_dashboard_token=${TOKEN}`,
            secFetchSite: "same-origin",
          }),
        ),
      ),
    ).toBe(true);

    expect(
      passedThrough(
        middleware(
          request("/api/memory", {
            method: "GET",
            cookie: `sakthai_dashboard_token=${TOKEN}`,
            origin: "https://evil.example",
            secFetchSite: "cross-site",
          }),
        ),
      ),
    ).toBe(true);

    expect(
      passedThrough(
        middleware(
          request("/api/workflows", {
            method: "POST",
            authorization: `Bearer ${TOKEN}`,
            origin: "https://evil.example",
            secFetchSite: "cross-site",
          }),
        ),
      ),
    ).toBe(true);
  });
});

describe("timingSafeEqual", () => {
  it("matches identical strings and empty strings", () => {
    expect(timingSafeEqual("", "")).toBe(true);
    expect(timingSafeEqual(TOKEN, TOKEN)).toBe(true);
    expect(timingSafeEqual("токен-🔑", "токен-🔑")).toBe(true);
  });

  it("rejects single-character differences and length mismatches", () => {
    expect(timingSafeEqual("X" + TOKEN.slice(1), TOKEN)).toBe(false);
    expect(timingSafeEqual(TOKEN.slice(0, 5) + "X" + TOKEN.slice(6), TOKEN)).toBe(false);
    expect(timingSafeEqual(TOKEN.slice(0, -1) + "X", TOKEN)).toBe(false);
    expect(timingSafeEqual(TOKEN.slice(0, -1), TOKEN)).toBe(false);
    expect(timingSafeEqual(`${TOKEN}x`, TOKEN)).toBe(false);
    expect(timingSafeEqual("", "a")).toBe(false);
  });
});

describe("vercel.json Content-Security-Policy & next.config.mjs standalone headers", () => {
  it("does not allow vercel.live or preview toolbar websocket origins", () => {
    const vercelConfig = JSON.parse(
      readFileSync(path.resolve(__dirname, "../../vercel.json"), "utf8"),
    ) as {
      headers?: Array<{
        source?: string;
        headers?: Array<{ key?: string; value?: string }>;
      }>;
    };

    const cspHeaders = (vercelConfig.headers ?? [])
      .flatMap((entry) => entry.headers ?? [])
      .filter((header) => header.key?.toLowerCase() === "content-security-policy");

    expect(cspHeaders.length).toBeGreaterThan(0);
    for (const header of cspHeaders) {
      expect(header.value).toBeTruthy();
      expect(header.value).not.toContain("vercel.live");
      expect(header.value).not.toContain("pusher.com");
      expect(header.value).toContain("frame-src 'none'");
    }
  });

  it("mirrors vercel.json security headers and /api/:path* Cache-Control in next.config.mjs (SEC-39)", async () => {
    const vercelConfig = JSON.parse(
      readFileSync(path.resolve(__dirname, "../../vercel.json"), "utf8"),
    ) as {
      headers?: Array<{
        source?: string;
        headers?: Array<{ key: string; value: string }>;
      }>;
    };
    const nextConfigMod = (await import("../../next.config.mjs")) as {
      default: {
        headers?: () => Promise<
          Array<{ source: string; headers: Array<{ key: string; value: string }> }>
        >;
      };
    };

    expect(typeof nextConfigMod.default.headers).toBe("function");
    const rules = await nextConfigMod.default.headers!();
    const globalRule = rules.find((r) => r.source === "/:path*" || r.source === "/(.*)");
    expect(globalRule).toBeDefined();

    const globalHeaderMap = new Map(
      (globalRule?.headers ?? []).map((h) => [h.key.toLowerCase(), h.value]),
    );
    const vercelGlobal = vercelConfig.headers?.find((r) => r.source === "/(.*)");
    const vercelHeaderMap = new Map(
      (vercelGlobal?.headers ?? []).map((h) => [h.key.toLowerCase(), h.value]),
    );

    for (const key of [
      "content-security-policy",
      "strict-transport-security",
      "x-frame-options",
      "x-content-type-options",
      "referrer-policy",
      "permissions-policy",
    ]) {
      expect(globalHeaderMap.get(key), key).toBe(vercelHeaderMap.get(key));
    }

    const apiRule = rules.find((r) => r.source === "/api/:path*");
    expect(apiRule).toBeDefined();
    const cacheControl = apiRule?.headers.find((h) => h.key.toLowerCase() === "cache-control");
    expect(cacheControl?.value).toContain("no-store");
  });
});
