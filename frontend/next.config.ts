import type { NextConfig } from "next";

// Static export: the UI is plain HTML/JS served from any static host and talks to the API over HTTPS.
const config: NextConfig = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
  reactStrictMode: true,
};

export default config;
