import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EventEmitter } from "node:events";

interface MockChildProcess extends EventEmitter {
  stdout: EventEmitter;
  stderr: EventEmitter;
  killed: boolean;
  kill: (signal?: string) => boolean;
}

const mockChild = new EventEmitter() as unknown as MockChildProcess;
mockChild.stdout = new EventEmitter();
mockChild.stderr = new EventEmitter();
mockChild.killed = false;
mockChild.kill = vi.fn().mockReturnValue(true);

vi.mock("node:child_process", () => ({
  spawn: vi.fn(() => mockChild),
}));

import { spawn } from "node:child_process";
import { POST as runnerPOST } from "@/app/api/gateway/runner/route";

const RUNNER_SECRET = "secret-runner-pass-99";
const AUTH_HEADERS = {
  "Content-Type": "application/json",
  Authorization: `Bearer ${RUNNER_SECRET}`,
};

describe("POST /api/gateway/runner", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("SAKTHAI_RUNNER_SECRET", RUNNER_SECRET);
    vi.stubEnv("SAKTHAI_RUNNER_TOKEN", "");
    vi.stubEnv("SAKTHAI_API_TOKEN", "");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("fails closed with 503 when no runner secret is configured", async () => {
    vi.stubEnv("SAKTHAI_RUNNER_SECRET", "");
    const req = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({ persona: "sakthai", task: "Say hi" }),
      headers: AUTH_HEADERS,
    });
    const res = await runnerPOST(req);
    expect(res.status).toBe(503);
  });

  it("does not accept the data API token in place of a runner secret", async () => {
    vi.stubEnv("SAKTHAI_RUNNER_SECRET", "");
    vi.stubEnv("SAKTHAI_API_TOKEN", RUNNER_SECRET);
    const req = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({ persona: "sakthai", task: "Say hi" }),
      headers: AUTH_HEADERS,
    });
    const res = await runnerPOST(req);
    expect(res.status).toBe(503);
    expect(spawn).not.toHaveBeenCalled();
  });

  it("passes the operator's hardening settings to the run", async () => {
    const hardening = {
      SAKTHAI_MCP_SECURITY_LEVEL: "strict",
      SAKTHAI_APPROVED_MCP: "docs",
      SAKTHAI_MCP_SANDBOX: "1",
      SAKTHAI_NO_MCP: "1",
      SAKTHAI_STATELESS: "1",
    };
    for (const [name, value] of Object.entries(hardening)) vi.stubEnv(name, value);
    vi.stubEnv("SAKTHAI_RUNNER_TEST_UNLISTED", "x");
    const req = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({ persona: "sakthai", task: "Say hi", dryRun: true }),
      headers: AUTH_HEADERS,
    });
    const res = await runnerPOST(req);
    expect(res.status).toBe(200);
    const env = vi.mocked(spawn).mock.calls[0][2]?.env;
    expect(env).toMatchObject(hardening);
    expect(env).not.toHaveProperty("SAKTHAI_RUNNER_TEST_UNLISTED");
    await res.body?.cancel();
  });

  it("rejects invalid JSON request body with 400", async () => {
    const req = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: "invalid-json",
      headers: AUTH_HEADERS,
    });
    const res = await runnerPOST(req);
    expect(res.status).toBe(400);
    const data = await res.json();
    expect(data.error).toMatch(/Invalid JSON/i);
  });

  it("rejects invalid or missing persona with 400", async () => {
    const req = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({ persona: "unknown_bot", task: "Check status" }),
      headers: AUTH_HEADERS,
    });
    const res = await runnerPOST(req);
    expect(res.status).toBe(400);
    const data = await res.json();
    expect(data.error).toMatch(/Invalid persona/i);
  });

  it("rejects empty or whitespace-only task with 400", async () => {
    const req = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({ persona: "sakthai", task: "   " }),
      headers: AUTH_HEADERS,
    });
    const res = await runnerPOST(req);
    expect(res.status).toBe(400);
    const data = await res.json();
    expect(data.error).toMatch(/Task must be a non-empty string/i);
  });

  it("streams starting status and child stdout/stderr events over SSE", async () => {
    const req = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({
        persona: "sakjules",
        task: "Check status",
        dryRun: true,
        fast: true,
      }),
      headers: AUTH_HEADERS,
    });

    const res = await runnerPOST(req);
    expect(res.status).toBe(200);
    expect(res.headers.get("Content-Type")).toContain("text/event-stream");

    const reader = res.body!.getReader();
    const decoder = new TextDecoder();

    // 1. Read the initial "starting" status event
    const firstRead = await reader.read();
    expect(firstRead.done).toBe(false);
    const firstText = decoder.decode(firstRead.value);
    expect(firstText).toContain('"status":"starting"');
    expect(firstText).toContain('"persona":"sakjules"');
    expect(firstText).toContain('"dryRun":true');
    const firstPayload = JSON.parse(firstText.replace(/^data:\s*/, "").trim());
    expect(firstPayload).not.toHaveProperty("cwd");

    // 2. Emit simulated stdout from subprocess
    setTimeout(() => {
      mockChild.stdout.emit("data", Buffer.from("Preflight validation complete.\n"));
      mockChild.stderr.emit("data", Buffer.from("Warning: verbose flag active.\n"));
      mockChild.emit("close", 0, null);
    }, 10);

    let streamOutput = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      streamOutput += decoder.decode(value, { stream: true });
    }

    expect(streamOutput).toContain('"type":"stdout"');
    expect(streamOutput).toContain("Preflight validation complete.");
    expect(streamOutput).toContain('"type":"stderr"');
    expect(streamOutput).toContain("Warning: verbose flag active.");
    expect(streamOutput).toContain('"type":"exit"');
    expect(streamOutput).toContain('"code":0');
  });

  it("enforces runner auth token when configured in environment", async () => {
    // 1. Missing or invalid token -> 401
    const unauthReq = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({ persona: "sakthai", task: "Say hi" }),
      headers: { "Content-Type": "application/json" },
    });
    const unauthRes = await runnerPOST(unauthReq);
    expect(unauthRes.status).toBe(401);

    // 2. Valid Bearer token -> 200 stream
    const authReq = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({ persona: "sakthai", task: "Say hi" }),
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer secret-runner-pass-99",
      },
    });
    const authRes = await runnerPOST(authReq);
    expect(authRes.status).toBe(200);
  });

  it("rejects tasks exceeding 16,000 characters with 400", async () => {
    const req = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({
        persona: "sakthai",
        task: "x".repeat(16_001),
      }),
      headers: AUTH_HEADERS,
    });
    const res = await runnerPOST(req);
    expect(res.status).toBe(400);
    const data = await res.json();
    expect(data.error).toMatch(/maximum length/i);
    expect(spawn).not.toHaveBeenCalled();
  });

  it("passes '--' immediately before task to prevent CLI flag injection", async () => {
    const req = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({
        persona: "sakthai",
        task: "--provider=ollama",
      }),
      headers: AUTH_HEADERS,
    });
    const res = await runnerPOST(req);
    expect(res.status).toBe(200);

    const mockedSpawn = vi.mocked(spawn);
    expect(mockedSpawn).toHaveBeenCalledTimes(1);
    const [cmd, args] = mockedSpawn.mock.calls[0];
    expect(cmd).toBe("uv");
    expect(args.slice(-2)).toEqual(["--", "--provider=ollama"]);
  });

  it("omits --model when model starts with '-' or exceeds 128 characters", async () => {
    const evilReq = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({
        persona: "sakthai",
        task: "hello",
        model: "--evil",
      }),
      headers: AUTH_HEADERS,
    });
    const evilRes = await runnerPOST(evilReq);
    expect(evilRes.status).toBe(200);

    const longReq = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({
        persona: "sakthai",
        task: "hello",
        model: "a".repeat(129),
      }),
      headers: AUTH_HEADERS,
    });
    const longRes = await runnerPOST(longReq);
    expect(longRes.status).toBe(200);

    const validReq = new Request("http://localhost/api/gateway/runner", {
      method: "POST",
      body: JSON.stringify({
        persona: "sakthai",
        task: "hello",
        model: "google/gemini-2.5-pro",
      }),
      headers: AUTH_HEADERS,
    });
    const validRes = await runnerPOST(validReq);
    expect(validRes.status).toBe(200);

    const mockedSpawn = vi.mocked(spawn);
    expect(mockedSpawn).toHaveBeenCalledTimes(3);

    const evilArgs = mockedSpawn.mock.calls[0][1];
    expect(evilArgs).not.toContain("--model");
    expect(evilArgs).not.toContain("--evil");

    const longArgs = mockedSpawn.mock.calls[1][1];
    expect(longArgs).not.toContain("--model");

    const validArgs = mockedSpawn.mock.calls[2][1];
    const modelIdx = validArgs.indexOf("--model");
    expect(modelIdx).toBeGreaterThan(-1);
    expect(validArgs[modelIdx + 1]).toBe("google/gemini-2.5-pro");
    expect(validArgs.slice(-2)).toEqual(["--", "hello"]);
  });
});
