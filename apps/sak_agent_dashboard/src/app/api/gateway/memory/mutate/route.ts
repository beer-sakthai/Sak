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

async function proxyUpstreamResponse(res: Response): Promise<NextResponse> {
  const text = await res.text();
  try {
    const data: unknown = text ? JSON.parse(text) : {};
    return NextResponse.json(data, { status: res.status });
  } catch {
    return NextResponse.json(
      {
        ok: false,
        status: "error",
        error: `Gateway returned non-JSON response (status ${res.status}): ${text.slice(0, 200)}`,
      },
      { status: res.ok ? 502 : res.status }
    );
  }
}

export async function POST(request: NextRequest) {
  const { baseUrl, token } = getGatewayConfig();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  try {
    const body = await request.json();
    const signal = AbortSignal.any([
      request.signal,
      AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    ]);
    const res = await fetch(`${baseUrl}/v1/memory/facts`, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
      signal,
    });
    return await proxyUpstreamResponse(res);
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json(
      { ok: false, status: "error", error: message },
      { status: 500 }
    );
  }
}

export async function DELETE(request: NextRequest) {
  const { baseUrl, token } = getGatewayConfig();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  try {
    const searchParams = request.nextUrl.searchParams;
    const id = searchParams.get("id");
    const persona = searchParams.get("persona") || "sakthai";
    const confirmed = searchParams.get("confirmed") || "false";

    let payload: Record<string, unknown> = { id, persona, confirmed: confirmed === "true" };
    try {
      const body = await request.json();
      payload = { ...payload, ...body };
    } catch {
      // Body is optional if query params are present
    }

    const signal = AbortSignal.any([
      request.signal,
      AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    ]);
    const res = await fetch(`${baseUrl}/v1/memory/facts/delete`, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      signal,
    });
    return await proxyUpstreamResponse(res);
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json(
      { ok: false, status: "error", error: message },
      { status: 500 }
    );
  }
}
