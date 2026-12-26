import { NextRequest, NextResponse } from "next/server";

export const runtime = "nodejs";

const DEFAULT_GATEWAY_URL = "http://127.0.0.1:8080";
const MAX_MEMORY_CONTENT_CHARS = 4000;

const ALLOWED_PERSONAS = [
  "sakthai",
  "sakking",
  "saksee",
  "sakjules",
  "saksit",
  "saktan",
  "shared",
] as const;

type AllowedPersona = (typeof ALLOWED_PERSONAS)[number];

const RUNTIME_SECRET_ENV_VARS = [
  "SAKTHAI_GATEWAY_TOKEN",
  "SAKTHAI_API_TOKEN",
  "SAKTHAI_GATEWAY_BEARER_TOKEN",
  "SAKTHAI_DASHBOARD_TOKEN",
  "SAKTHAI_RUNNER_SECRET",
  "SAKTHAI_RUNNER_TOKEN",
  "FIGMA_ACCESS_TOKEN",
  "FIGMA_TOKEN",
  "EDGE_CONFIG",
  "LAUNCHDARKLY_SDK_KEY",
  "LD_SDK_KEY",
] as const;

function redactSecrets(text: string): string {
  let redacted = text
    .replace(/\b(sk-[a-zA-Z0-9_-]{20,})\b/g, "[REDACTED_API_KEY]")
    .replace(/\b(ghp_[a-zA-Z0-9]{20,})\b/g, "[REDACTED_TOKEN]")
    .replace(/\b(hf_[a-zA-Z0-9]{20,})\b/g, "[REDACTED_HF_TOKEN]")
    .replace(/\b(sdk-[A-Za-z0-9-]{20,})\b/g, "[REDACTED_TOKEN]")
    .replace(/\b(AIza[0-9A-Za-z_-]{20,})\b/g, "[REDACTED_API_KEY]")
    .replace(/\b(AKIA[0-9A-Z]{16})\b/g, "[REDACTED_AWS_KEY]")
    .replace(/\bBearer\s+[A-Za-z0-9._~+/=-]{8,}/gi, "Bearer [REDACTED_TOKEN]");

  const runtimeSecrets = RUNTIME_SECRET_ENV_VARS
    .map((name) => process.env[name]?.trim())
    .filter((value): value is string => Boolean(value && value.length >= 4))
    .sort((a, b) => b.length - a.length);

  for (const secret of runtimeSecrets) {
    redacted = redacted.split(secret).join("[REDACTED_TOKEN]");
  }

  return redacted;
}

function getGatewayConfig() {
  const baseUrl = (
    process.env.SAKTHAI_GATEWAY_URL ||
    process.env.NEXT_PUBLIC_GATEWAY_URL ||
    DEFAULT_GATEWAY_URL
  ).replace(/\/$/, "");
  const token =
    process.env.SAKTHAI_GATEWAY_TOKEN ||
    process.env.SAKTHAI_API_TOKEN ||
    process.env.SAKTHAI_GATEWAY_BEARER_TOKEN ||
    "";
  return { baseUrl, token };
}

export async function POST(request: NextRequest) {
  let body: Record<string, unknown>;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json(
      { ok: false, error: "Invalid JSON in request body" },
      { status: 400 }
    );
  }

  const id = Number(body.id);
  if (!Number.isFinite(id) || id <= 0) {
    return NextResponse.json(
      { ok: false, error: "Valid numeric fact 'id' is required" },
      { status: 400 }
    );
  }

  const rawValue = body.value;
  if (typeof rawValue !== "string" || !rawValue.trim()) {
    return NextResponse.json(
      { ok: false, error: "Non-empty string 'value' is required" },
      { status: 400 }
    );
  }

  const rawPersona = typeof body.persona === "string" ? body.persona.trim().toLowerCase() : "sakthai";
  if (!ALLOWED_PERSONAS.includes(rawPersona as AllowedPersona)) {
    return NextResponse.json(
      { ok: false, error: `Invalid persona '${body.persona}'. Allowed: ${ALLOWED_PERSONAS.join(", ")}` },
      { status: 400 }
    );
  }
  const persona = rawPersona as AllowedPersona;

  const cleanValue = redactSecrets(rawValue.trim()).slice(0, MAX_MEMORY_CONTENT_CHARS);
  const cleanKey =
    body.key === null
      ? null
      : typeof body.key === "string"
        ? (body.key.trim() ? redactSecrets(body.key.trim()) : null)
        : undefined;
  const cleanKind = typeof body.kind === "string" && body.kind.trim() ? body.kind.trim().toLowerCase() : undefined;
  const cleanTags: string[] | undefined = Array.isArray(body.tags)
    ? body.tags.map((t) => redactSecrets(String(t).trim())).filter(Boolean)
    : undefined;

  const { baseUrl, token } = getGatewayConfig();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  try {
    const res = await fetch(`${baseUrl}/v1/memory/facts/edit`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        id,
        persona,
        value: cleanValue,
        key: cleanKey,
        kind: cleanKind,
        tags: cleanTags,
      }),
      signal: AbortSignal.timeout(1500),
    });

    const data = await res.json();
    return NextResponse.json(data, { status: res.status });
  } catch {
    // Only the gateway applies the memory guardrails, so there is no direct write.
    return NextResponse.json(
      { ok: false, status: "unavailable", error: "The gateway is not reachable, so the fact was not changed." },
      { status: 503 }
    );
  }
}
