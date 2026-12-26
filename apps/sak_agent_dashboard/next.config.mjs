import { withBotId } from "botid/next/config";

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  reactStrictMode: true,

  // `X-Powered-By: Next.js` names the framework on every response. It buys
  // nothing and it is the one header in the set that vercel.json cannot remove,
  // so it is turned off at the source. Consistent with the rest of the header
  // policy there.
  poweredByHeader: false,

  // Both are barrel files: an unqualified `import { Activity } from
  // "lucide-react"` pulls the whole index into the module graph, and the same
  // goes for recharts. Next rewrites those to per-module imports, which is
  // worth a large fraction of this app's client bundle — the icons alone are
  // imported from a dozen components.
  //
  // lucide-react is on Next's built-in list already; recharts is not, and it is
  // the bigger of the two. Naming both keeps the optimisation explicit rather
  // than dependent on a default that can change between minors.
  experimental: {
    optimizePackageImports: ["lucide-react", "recharts"],
  },

  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "X-DNS-Prefetch-Control", value: "off" },
          { key: "Cross-Origin-Resource-Policy", value: "same-origin" },
          {
            key: "Permissions-Policy",
            value: "camera=(), microphone=(), geolocation=(), interest-cohort=()",
          },
          {
            key: "Strict-Transport-Security",
            value: "max-age=63072000; includeSubDomains; preload",
          },
          { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
          { key: "X-Robots-Tag", value: "noindex, nofollow" },
          {
            key: "Content-Security-Policy",
            value:
              "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; frame-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'; manifest-src 'self'",
          },
        ],
      },
      {
        source: "/api/:path*",
        headers: [
          { key: "Cache-Control", value: "no-store, max-age=0, must-revalidate" },
        ],
      },
    ];
  },
};

export default withBotId(nextConfig);
