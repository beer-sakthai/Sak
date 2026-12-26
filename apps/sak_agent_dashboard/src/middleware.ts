import { NextResponse, type NextRequest } from "next/server";

const _ENCODER = new TextEncoder();

export function timingSafeEqual(a: string, b: string): boolean {
  const bufA = _ENCODER.encode(a);
  const bufB = _ENCODER.encode(b);
  const maxLen = Math.max(bufA.length, bufB.length);
  let diff = bufA.length ^ bufB.length;
  for (let i = 0; i < maxLen; i++) {
    diff |= (bufA[i] ?? 0) ^ (bufB[i] ?? 0);
  }
  return diff === 0;
}

export function middleware(request: NextRequest) {
  if (request.nextUrl.pathname === "/api/health") return NextResponse.next();

  const expected = process.env.SAKTHAI_DASHBOARD_TOKEN?.trim();
  if (!expected) {
    return NextResponse.json(
      { ok: false, error: "Dashboard authentication is not configured." },
      { status: 503 },
    );
  }

  const authorization = request.headers.get("authorization") ?? "";
  const bearer = authorization.match(/^Bearer\s+(.+)$/i)?.[1]?.trim();
  if (bearer !== undefined && timingSafeEqual(bearer, expected)) {
    return NextResponse.next();
  }

  const cookie = request.cookies.get("sakthai_dashboard_token")?.value;
  if (cookie !== undefined && timingSafeEqual(cookie, expected)) {
    const isMutating = !["GET", "HEAD", "OPTIONS"].includes(request.method.toUpperCase());
    if (isMutating) {
      const origin = request.headers.get("origin");
      const fetchSite = request.headers.get("sec-fetch-site");
      const hasOrigin = origin !== null;
      const hasFetchSite = fetchSite !== null;
      const originOk = !hasOrigin || origin === request.nextUrl.origin;
      const fetchSiteOk = !hasFetchSite || fetchSite === "same-origin";
      const sameOrigin = (hasOrigin || hasFetchSite) && originOk && fetchSiteOk;
      if (!sameOrigin) {
        return NextResponse.json(
          { ok: false, error: "Forbidden: cross-origin mutation" },
          { status: 403 },
        );
      }
    }
    return NextResponse.next();
  }

  return NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401 });
}

export const config = { matcher: ["/api/:path*"] };
