import type { NextConfig } from "next";

const backendOrigin = (process.env.RESTAURANTAI_BACKEND_ORIGIN || "http://127.0.0.1:8000").replace(/\/+$/, "");

const nextConfig: NextConfig = {
  // Gemini image generation is bounded to 180 seconds by the backend. Leave
  // room for backend response handling so Next's default 30-second rewrite
  // timeout does not replace the useful backend result with a generic 500.
  experimental: {
    proxyTimeout: 210_000,
  },
  // Keep file watching and module resolution inside the frontend project.
  turbopack: {
    root: process.cwd(),
  },
  async rewrites() {
    return [
      { source: "/health", destination: `${backendOrigin}/health` },
      { source: "/api/:path*", destination: `${backendOrigin}/api/:path*` },
      { source: "/uploads/:path*", destination: `${backendOrigin}/uploads/:path*` },
    ];
  },
};

export default nextConfig;
