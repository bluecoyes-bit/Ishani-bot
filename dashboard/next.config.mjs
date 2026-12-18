import path from "node:path";
import { fileURLToPath } from "node:url";

const dashboardDir = path.dirname(fileURLToPath(import.meta.url));

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // Standalone output: `next build` emits a self-contained server in
  // .next/standalone (no node_modules needed at runtime). The Dockerfile
  // copies that artifact into the Python image so the bot can serve the
  // dashboard with just the Node runtime — no npm install on the host.
  output: "standalone",
  // Explicit alias so "@/..." resolves on case-sensitive Linux hosts even if
  // the tsconfig paths mapping is not picked up by the bundler there.
  webpack: (config) => {
    config.resolve.alias["@"] = dashboardDir;
    return config;
  },
  // The dashboard lives at "/"; keep the bookmarked /dashboard URL working.
  async redirects() {
    return [{ source: "/dashboard", destination: "/", permanent: false }];
  },
  // /api/* is handled by app/api/[...path]/route.ts at runtime so
  // API_BACKEND_URL is read from the actual bot-launched process.
};

export default nextConfig;
