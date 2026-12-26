import { NextRequest, NextResponse } from "next/server";

const DEFAULT_GATEWAY_URL = "http://127.0.0.1:8080";
const UPSTREAM_TIMEOUT_MS = 10_000;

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

export async function GET(request?: NextRequest) {
  const { baseUrl, token } = getGatewayConfig();
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  try {
    const timeoutSignal = AbortSignal.timeout(UPSTREAM_TIMEOUT_MS);
    const signal = request?.signal
      ? AbortSignal.any([request.signal, timeoutSignal])
      : timeoutSignal;
    const res = await fetch(`${baseUrl}/v1/memory/shards`, {
      method: "GET",
      headers,
      cache: "no-store",
      signal,
    });
    const text = await res.text();
    let data: unknown;
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      return NextResponse.json(
        {
          ok: false,
          error: `Gateway returned non-JSON response (status ${res.status}): ${text.slice(0, 200)}`,
          shards: [],
          total_shards: 0,
          total_facts: 0,
          total_observations: 0,
          total_size_bytes: 0,
        },
        { status: res.ok ? 502 : res.status }
      );
    }
    return NextResponse.json(data, { status: res.status });
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json(
      {
        ok: false,
        error: message,
        shards: [],
        total_shards: 0,
        total_facts: 0,
        total_observations: 0,
        total_size_bytes: 0,
      },
      { status: 200 }
    );
  }
}
