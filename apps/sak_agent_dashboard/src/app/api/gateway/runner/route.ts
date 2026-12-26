/**
 * `POST /api/gateway/runner` — Direct subprocess execution engine with streaming SSE.
 *
 * When the standalone Runtime Gateway (:8080) is offline, this route spawns
 * `sakthai run "<task>" --persona <persona>` as a secure child process and streams
 * stdout/stderr lines as Server-Sent Events directly to the dashboard terminal drawer.
 */

import { spawn } from "node:child_process";
import { timingSafeEqual } from "node:crypto";
import fs from "node:fs";
import path from "node:path";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const VALID_PERSONAS = new Set([
  "sakthai",
  "sakking",
  "saksee",
  "sakjules",
  "saksit",
  "saktan",
]);

const VALID_PROVIDERS = new Set([
  "anthropic",
  "google",
  "openai",
  "ollama",
  "gateway",
  "huggingface",
]);

interface RunnerRequestBody {
  persona?: string;
  task?: string;
  dryRun?: boolean;
  fast?: boolean;
  stateless?: boolean;
  maxIterations?: number;
  model?: string;
  provider?: string;
}

const MAX_CONCURRENT_RUNS = 3;
const RATE_LIMIT_MAX_REQUESTS = 20;
const RATE_LIMIT_WINDOW_MS = 60_000;
const SUBPROCESS_TIMEOUT_MS = 300_000;
const SIGKILL_GRACE_MS = 5_000;

let cachedRepoRoot: string | null = null;
let activeRuns = 0;
const requestTimestamps: number[] = [];

function tokenMatches(candidate: string, expected: string): boolean {
  const left = Buffer.from(candidate, "utf8");
  const right = Buffer.from(expected, "utf8");
  return left.length === right.length && timingSafeEqual(left, right);
}

function runnerEnvironment(): NodeJS.ProcessEnv {
  const allowed = new Set([
    "HOME",
    "PATH",
    "LANG",
    "LC_ALL",
    "PYTHONPATH",
    "PYTHONUNBUFFERED",
    "SAKTHAI_HOME",
    "SAKTHAI_API_URL",
    "SAKTHAI_API_TOKEN",
    "SAKTHAI_GATEWAY_URL",
    "SAKTHAI_GATEWAY_TOKEN",
    "ANTHROPIC_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "HF_TOKEN",
    "OLLAMA_HOST",
    // Hardening the operator set must reach the run, or it falls back to defaults.
    "SAKTHAI_MCP_SECURITY_LEVEL",
    "SAKTHAI_APPROVED_MCP",
    "SAKTHAI_MCP_SANDBOX",
    "SAKTHAI_NO_MCP",
    "SAKTHAI_STATELESS",
  ]);
  return Object.fromEntries(
    Object.entries(process.env).filter(([key]) => allowed.has(key)),
  ) as NodeJS.ProcessEnv;
}

async function findRepoRoot(): Promise<string> {
  if (cachedRepoRoot) return cachedRepoRoot;
  let curr = process.cwd();
  for (let i = 0; i < 5; i++) {
    try {
      await fs.promises.access(path.join(curr, "pyproject.toml"));
      await fs.promises.access(path.join(curr, "personas"));
      cachedRepoRoot = curr;
      return curr;
    } catch {
      // not at this directory level
    }
    const parent = path.dirname(curr);
    if (parent === curr) break;
    curr = parent;
  }
  cachedRepoRoot = process.cwd();
  return cachedRepoRoot;
}

export async function POST(request: Request): Promise<Response> {
  // No fallback to SAKTHAI_API_TOKEN: a token that reads data must not start runs.
  const authSecret = process.env.SAKTHAI_RUNNER_SECRET || process.env.SAKTHAI_RUNNER_TOKEN;
  if (!authSecret) {
    return Response.json(
      { error: "Runner authentication is not configured." },
      { status: 503 },
    );
  }
  const authHeader = request.headers.get("authorization") || "";
  const token = authHeader.replace(/^Bearer\s+/i, "").trim();
  if (!tokenMatches(token, authSecret)) {
    return Response.json(
      { error: "Unauthorized: Missing or invalid runner authorization token." },
      { status: 401 },
    );
  }

  const now = Date.now();
  while (requestTimestamps.length > 0 && now - requestTimestamps[0] >= RATE_LIMIT_WINDOW_MS) {
    requestTimestamps.shift();
  }
  if (requestTimestamps.length >= RATE_LIMIT_MAX_REQUESTS) {
    return Response.json(
      { error: "Too many runner requests. Rate limit exceeded." },
      { status: 429, headers: { "Retry-After": "60" } },
    );
  }
  requestTimestamps.push(now);

  let body: RunnerRequestBody;
  try {
    body = (await request.json()) as RunnerRequestBody;
  } catch {
    return Response.json(
      { error: "Invalid JSON request body." },
      { status: 400 }
    );
  }

  const persona = body.persona?.trim().toLowerCase();
  if (!persona || !VALID_PERSONAS.has(persona)) {
    return Response.json(
      {
        error: `Invalid persona '${body.persona}'. Must be one of: ${Array.from(VALID_PERSONAS).join(", ")}`,
      },
      { status: 400 }
    );
  }

  const task = body.task?.trim();
  if (!task || task.length === 0) {
    return Response.json(
      { error: "Task must be a non-empty string." },
      { status: 400 }
    );
  }
  if (task.length > 16_000) {
    return Response.json(
      { error: "Task exceeds maximum length." },
      { status: 400 }
    );
  }

  const repoRoot = await findRepoRoot();
  const args: string[] = [
    "run",
    "sakthai",
    "run",
    "--persona",
    persona,
    "--stream",
    "--verbose",
  ];

  if (body.dryRun) {
    args.push("--dry-run");
  }
  if (body.fast) {
    args.push("--fast");
  }
  if (body.stateless) {
    args.push("--stateless");
  }
  if (
    typeof body.maxIterations === "number" &&
    Number.isInteger(body.maxIterations) &&
    body.maxIterations >= 1 &&
    body.maxIterations <= 50
  ) {
    args.push("--max-iterations", String(body.maxIterations));
  }
  if (
    typeof body.model === "string" &&
    /^[a-zA-Z0-9][a-zA-Z0-9_\-./:]{0,127}$/.test(body.model.trim())
  ) {
    args.push("--model", body.model.trim());
  }
  if (
    typeof body.provider === "string" &&
    VALID_PROVIDERS.has(body.provider.trim().toLowerCase())
  ) {
    args.push("--provider", body.provider.trim().toLowerCase());
  }
  args.push("--", task);

  if (activeRuns >= MAX_CONCURRENT_RUNS) {
    return Response.json(
      { error: "Too many concurrent runner processes. Try again later." },
      { status: 429, headers: { "Retry-After": "5" } },
    );
  }
  activeRuns += 1;

  let slotReleased = false;
  const releaseSlot = () => {
    if (!slotReleased) {
      slotReleased = true;
      activeRuns = Math.max(0, activeRuns - 1);
    }
  };

  let child: ReturnType<typeof spawn> | null = null;
  let childExited = false;
  let timeoutId: ReturnType<typeof setTimeout> | null = null;
  let killTimerId: ReturnType<typeof setTimeout> | null = null;

  const clearTimers = () => {
    if (timeoutId !== null) {
      clearTimeout(timeoutId);
      timeoutId = null;
    }
    if (killTimerId !== null) {
      clearTimeout(killTimerId);
      killTimerId = null;
    }
  };

  const terminateChild = () => {
    if (!child || childExited) return;
    try {
      child.kill("SIGTERM");
    } catch {
      // ignore
    }
    if (killTimerId === null) {
      killTimerId = setTimeout(() => {
        killTimerId = null;
        if (child && !childExited) {
          try {
            child.kill("SIGKILL");
          } catch {
            // ignore
          }
        }
      }, SIGKILL_GRACE_MS);
      killTimerId.unref?.();
    }
  };

  const onAbort = () => {
    terminateChild();
  };

  const cleanup = () => {
    childExited = true;
    clearTimers();
    request.signal.removeEventListener("abort", onAbort);
    releaseSlot();
  };

  let stream: ReadableStream;
  try {
    stream = new ReadableStream({
      start(controller) {
        const encoder = new TextEncoder();
        let streamClosed = false;

        const safeClose = () => {
          if (!streamClosed) {
            streamClosed = true;
            try {
              controller.close();
            } catch {
              // Already closed or detached
            }
          }
        };

        const sendEvent = (eventData: Record<string, unknown>) => {
          if (streamClosed) return;
          try {
            controller.enqueue(
              encoder.encode(`data: ${JSON.stringify(eventData)}\n\n`)
            );
          } catch {
            // Stream controller may be closed if client disconnected
          }
        };

        sendEvent({
          type: "status",
          status: "starting",
          persona,
          dryRun: Boolean(body.dryRun),
          cmd: `uv ${args.join(" ")}`,
          timestamp: new Date().toISOString(),
        });

        try {
          child = spawn("uv", args, {
            cwd: repoRoot,
            env: { ...runnerEnvironment(), PYTHONUNBUFFERED: "1" },
            shell: false,
          });

          timeoutId = setTimeout(() => {
            timeoutId = null;
            if (!childExited) {
              sendEvent({
                type: "error",
                error: `Runner process timed out after ${Math.round(SUBPROCESS_TIMEOUT_MS / 1000)}s.`,
              });
              terminateChild();
            }
          }, SUBPROCESS_TIMEOUT_MS);
          timeoutId.unref?.();

          child.stdout?.on("data", (chunk: Buffer) => {
            sendEvent({
              type: "stdout",
              text: chunk.toString("utf-8"),
            });
          });

          child.stderr?.on("data", (chunk: Buffer) => {
            sendEvent({
              type: "stderr",
              text: chunk.toString("utf-8"),
            });
          });

          child.on("error", (err: Error) => {
            sendEvent({
              type: "error",
              error: err.message,
            });
            sendEvent({
              type: "exit",
              code: 1,
              status: "failed",
              timestamp: new Date().toISOString(),
            });
            cleanup();
            safeClose();
          });

          child.on("close", (code: number | null, signal: string | null) => {
            const isAborted = Boolean(signal) || code === 130 || code === 143;
            const exitCode = signal ? null : (code ?? 0);
            sendEvent({
              type: "exit",
              code: exitCode,
              signal: signal ?? null,
              status: isAborted ? "aborted" : (exitCode === 0 ? "success" : "failed"),
              timestamp: new Date().toISOString(),
            });
            cleanup();
            safeClose();
          });
        } catch (err: unknown) {
          const message = err instanceof Error ? err.message : String(err);
          sendEvent({
            type: "error",
            error: `Failed to spawn process: ${message}`,
          });
          sendEvent({
            type: "exit",
            code: 1,
            status: "failed",
            timestamp: new Date().toISOString(),
          });
          cleanup();
          safeClose();
        }

        // Handle client cancellation/abort
        if (request.signal.aborted) {
          onAbort();
        } else {
          request.signal.addEventListener("abort", onAbort);
        }
      },
      cancel() {
        terminateChild();
      },
    });
  } catch (err) {
    cleanup();
    throw err;
  }

  return new Response(stream, {
    headers: {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-cache, no-transform",
      Connection: "keep-alive",
      "X-Accel-Buffering": "no",
    },
  });
}
