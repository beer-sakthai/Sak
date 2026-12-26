import { NextRequest, NextResponse } from "next/server";

const DEFAULT_GATEWAY_URL = "http://127.0.0.1:8080";
const UPSTREAM_TIMEOUT_MS = 10_000;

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

export async function GET(request: NextRequest) {
  const rawPersonaParam = request.nextUrl.searchParams.get("persona");
  const normalizedPersona =
    rawPersonaParam === null || rawPersonaParam.trim() === ""
      ? "sakjules"
      : rawPersonaParam.trim().toLowerCase();
  if (!ALLOWED_PERSONAS.includes(normalizedPersona as AllowedPersona)) {
    return NextResponse.json(
      {
        ok: false,
        error: `Invalid persona '${rawPersonaParam}'. Allowed: ${ALLOWED_PERSONAS.join(", ")}`,
      },
      { status: 400 }
    );
  }
  const persona: AllowedPersona = normalizedPersona as AllowedPersona;

  const { baseUrl, token } = getGatewayConfig();
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  try {
    const signal = AbortSignal.any([
      request.signal,
      AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    ]);
    const res = await fetch(`${baseUrl}/v1/personas/${encodeURIComponent(persona)}/memory`, {
      method: "GET",
      headers,
      cache: "no-store",
      signal,
    });
    if (!res.ok) {
      const errText = await res.text();
      return NextResponse.json(
        {
          ok: false,
          persona,
          error: `Gateway returned status ${res.status}: ${errText}`,
          facts_count: 0,
          observations_count: 0,
          facts: [],
          observations: [],
        },
        { status: 200 }
      );
    }
    const data = await res.json();
    return NextResponse.json(data, { status: res.status });
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json(
      {
        ok: false,
        persona,
        error: message,
        facts_count: 0,
        observations_count: 0,
        facts: [],
        observations: [],
      },
      { status: 200 }
    );
  }
}
