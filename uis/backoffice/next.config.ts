import type { NextConfig } from "next";

const apiOrigin = process.env.API_ORIGIN ?? "http://127.0.0.1:43180";

const nextConfig: NextConfig = {
  agentRules: false,
  devIndicators: false,
  allowedDevOrigins: ["127.0.0.1", "localhost"],
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${apiOrigin}/api/:path*`,
      },
      {
        source: "/auth/:path*",
        destination: `${apiOrigin}/auth/:path*`,
      },
      {
        source: "/users",
        destination: `${apiOrigin}/users`,
      },
      {
        source: "/profiles/:path*",
        destination: `${apiOrigin}/profiles/:path*`,
      },
      {
        source: "/inventory/:path*",
        destination: `${apiOrigin}/inventory/:path*`,
      },
      {
        source: "/telemetry/:path*",
        destination: `${apiOrigin}/telemetry/:path*`,
      },
      {
        source: "/reporting/:path*",
        destination: `${apiOrigin}/reporting/:path*`,
      },
      {
        source: "/knowledge/:path*",
        destination: `${apiOrigin}/knowledge/:path*`,
      },
      {
        source: "/agent/:path*",
        destination: `${apiOrigin}/agent/:path*`,
      },
    ];
  },
  env: {
    NEXT_PUBLIC_API_ORIGIN: apiOrigin,
  },
};

export default nextConfig;
