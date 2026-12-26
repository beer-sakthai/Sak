import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { POST as benchPOST } from "@/app/api/gateway/bench/route";
import { GET as healthGET } from "@/app/api/gateway/health/route";
import { GET as toolsGET, POST as toolsPOST } from "@/app/api/gateway/tools/route";
import { POST as chatPOST } from "@/app/api/gateway/chat/route";
import GatewayPlayground from "@/components/GatewayPlayground";

describe("Gateway API Routes", () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  describe("GET /api/gateway/health", () => {
    it("returns healthy payload when runtime gateway responds 200", async () => {
      global.fetch = vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ status: "ok", gateway: "sakthai-runtime-gateway", uptime_seconds: 42 }),
      });

      const res = await healthGET();
      expect(res.status).toBe(200);
      const data = await res.json();
      expect(data.ok).toBe(true);
      expect(data.status).toBe("ok");
      expect(data.gateway).toBe("sakthai-runtime-gateway");
    });

    it("returns offline message gracefully when runtime gateway is unreachable", async () => {
      global.fetch = vi.fn().mockRejectedValue(new Error("ECONNREFUSED"));

      const res = await healthGET();
      expect(res.status).toBe(200);
      const data = await res.json();
      expect(data.ok).toBe(false);
      expect(data.status).toBe("offline");
      expect(data.message).toContain("Gateway is offline");
    });
  });

  describe("Tools API (/api/gateway/tools)", () => {
    it("GET proxies tool list from upstream runtime gateway", async () => {
      global.fetch = vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          tools: [
            {
              type: "function",
              function: { name: "test_tool", description: "A test tool", parameters: {} },
            },
          ],
        }),
      });

      const res = await toolsGET();
      expect(res.status).toBe(200);
      const data = await res.json();
      expect(data.tools).toHaveLength(1);
      expect(data.tools[0].function.name).toBe("test_tool");
    });

    it("POST executes tool and forwards status code", async () => {
      global.fetch = vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({ status: "success", tool: "read_file", result: "file contents" }),
      });

      const req = new Request("http://localhost/api/gateway/tools", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tool: "read_file", arguments: { path: "README.md" } }),
      });

      const res = await toolsPOST(req);
      expect(res.status).toBe(200);
      const data = await res.json();
      expect(data.status).toBe("success");
      expect(data.result).toBe("file contents");
    });

    it("GET forwards request.signal and cancels upstream body on non-OK status (QUAL-05)", async () => {
      const cancel = vi.fn().mockResolvedValue(undefined);
      const fetchMock = vi.fn().mockResolvedValue({
        ok: false,
        status: 503,
        body: { cancel },
      });
      global.fetch = fetchMock;

      const req = new Request("http://localhost/api/gateway/tools");
      const res = await toolsGET(req);
      expect(res.status).toBe(503);
      expect(cancel).toHaveBeenCalledTimes(1);
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/v1/tools"),
        expect.objectContaining({ signal: req.signal }),
      );
    });

    it("POST forwards request.signal and cancels upstream body on non-OK non-JSON error (QUAL-05)", async () => {
      const cancel = vi.fn().mockResolvedValue(undefined);
      const fetchMock = vi.fn().mockResolvedValue({
        ok: false,
        status: 502,
        bodyUsed: false,
        body: { cancel },
        json: async () => {
          throw new SyntaxError("Unexpected token");
        },
      });
      global.fetch = fetchMock;

      const req = new Request("http://localhost/api/gateway/tools", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tool: "read_file", arguments: {} }),
      });

      const res = await toolsPOST(req);
      expect(res.status).toBe(502);
      expect(cancel).toHaveBeenCalledTimes(1);
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/v1/tools/execute"),
        expect.objectContaining({ signal: req.signal }),
      );
    });
  });

  describe("Chat API (/api/gateway/chat)", () => {
    it("POST handles non-streaming completions request", async () => {
      global.fetch = vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({
          id: "chatcmpl-test",
          object: "chat.completion",
          choices: [
            {
              message: { role: "assistant", content: "Hello from SakThai gateway!" },
              finish_reason: "stop",
            },
          ],
        }),
      });

      const req = new Request("http://localhost/api/gateway/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages: [{ role: "user", content: "Hello" }],
          model: "sakthai:flash",
          stream: false,
        }),
      });

      const res = await chatPOST(req);
      expect(res.status).toBe(200);
      const data = await res.json();
      expect(data.choices[0].message.content).toBe("Hello from SakThai gateway!");
    });

    it("POST forwards request.signal and cancels unconsumed body on non-OK status (QUAL-05)", async () => {
      const cancel = vi.fn().mockResolvedValue(undefined);
      const fetchMock = vi.fn().mockResolvedValue({
        ok: false,
        status: 500,
        bodyUsed: false,
        body: { cancel },
        text: async () => "upstream exploded",
      });
      global.fetch = fetchMock;

      const req = new Request("http://localhost/api/gateway/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: [{ role: "user", content: "Hi" }] }),
      });

      const res = await chatPOST(req);
      expect(res.status).toBe(500);
      expect(cancel).toHaveBeenCalledTimes(1);
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/v1/chat/completions"),
        expect.objectContaining({ signal: req.signal }),
      );
    });
  });

  describe("Bench API (/api/gateway/bench)", () => {
    it("POST forwards benchmark payload with bearer token when configured", async () => {
      vi.stubEnv("SAKTHAI_GATEWAY_URL", "http://127.0.0.1:9090/");
      vi.stubEnv("SAKTHAI_GATEWAY_TOKEN", "bench-secret");
      const mockFetch = vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({ ok: true, requests: 12, p50_ms: 14.2 }),
      });
      global.fetch = mockFetch;

      const req = new NextRequest("http://localhost/api/gateway/bench", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ concurrency: 4, requests: 12, persona: "sakjules" }),
      });

      const res = await benchPOST(req);
      expect(res.status).toBe(200);
      const data = await res.json();
      expect(data.ok).toBe(true);
      expect(data.requests).toBe(12);
      expect(mockFetch).toHaveBeenCalledWith(
        "http://127.0.0.1:9090/v1/bench",
        expect.objectContaining({
          method: "POST",
          headers: expect.objectContaining({
            Authorization: "Bearer bench-secret",
          }),
        })
      );
    });

    it("POST forwards upstream error status and body text", async () => {
      global.fetch = vi.fn().mockResolvedValue({
        ok: false,
        status: 503,
        text: async () => "Gateway busy",
      });

      const req = new NextRequest("http://localhost/api/gateway/bench", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ concurrency: 2, requests: 4 }),
      });

      const res = await benchPOST(req);
      expect(res.status).toBe(503);
      const data = await res.json();
      expect(data.ok).toBe(false);
      expect(data.error).toContain("503");
      expect(data.error).toContain("Gateway busy");
    });

    it("POST returns 500 JSON error on network failure", async () => {
      global.fetch = vi.fn().mockRejectedValue(new Error("connect ECONNREFUSED"));

      const req = new NextRequest("http://localhost/api/gateway/bench", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ concurrency: 1, requests: 2 }),
      });

      const res = await benchPOST(req);
      expect(res.status).toBe(500);
      const data = await res.json();
      expect(data.ok).toBe(false);
      expect(data.error).toContain("ECONNREFUSED");
    });
  });
});

describe("GatewayPlayground UI Component", () => {
  beforeEach(() => {
    global.fetch = vi.fn().mockImplementation((url: string) => {
      if (typeof url === "string" && url.includes("/api/gateway/health")) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            ok: true,
            status: "ok",
            gateway: "sakthai-runtime-gateway",
            active_persona: "sakthai",
            allowed_origins: ["*"],
          }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({}),
      });
    });
  });

  it("renders persona switchers and tier preset selectors", async () => {
    render(<GatewayPlayground />);
    await screen.findByText(/Live :8080/i);

    expect(screen.getByText("Runtime Gateway")).toBeInTheDocument();
    expect(screen.getByText("SakThai")).toBeInTheDocument();
    expect(screen.getByText("SakSee")).toBeInTheDocument();
    expect(screen.getByText("SakJules")).toBeInTheDocument();
    expect(screen.getByText("SakKing")).toBeInTheDocument();
    expect(screen.getByText("SakSit")).toBeInTheDocument();
    expect(screen.getByText("SakTan")).toBeInTheDocument();

    // Check tier buttons
    expect(screen.getByText("Persona Default")).toBeInTheDocument();
    expect(screen.getByText(/Fast/i)).toBeInTheDocument();
    expect(screen.getByText(/Reasoning/i)).toBeInTheDocument();
    expect(screen.getAllByText(/Local/i).length).toBeGreaterThanOrEqual(1);
  });

  it("switches persona when clicking persona badge", async () => {
    render(<GatewayPlayground />);
    await screen.findByText(/Live :8080/i);

    const thaiBtn = screen.getByRole("button", { name: /SakThai/i });
    fireEvent.click(thaiBtn);

    expect(screen.getByText(/Chatting with SakThai/i)).toBeInTheDocument();
  });

  it("changes model tier when clicking tier buttons", async () => {
    render(<GatewayPlayground />);
    await screen.findByText(/Live :8080/i);

    const fastBtn = screen.getByRole("button", { name: /Fast/i });
    fireEvent.click(fastBtn);

    expect(screen.getAllByText(/gemini-2.5-flash/i).length).toBeGreaterThanOrEqual(1);
  });

  it("renders guardrail test action buttons", async () => {
    render(<GatewayPlayground />);
    await screen.findByText(/Live :8080/i);

    expect(screen.getByRole("button", { name: /Destructive: rm -rf \//i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Safe: echo/i })).toBeInTheDocument();
  });
});
