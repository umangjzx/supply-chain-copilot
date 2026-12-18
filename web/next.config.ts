import type { NextConfig } from "next";

// STATIC_EXPORT=1 builds plain HTML/JS into out/ so the FastAPI app can serve the dashboard from the
// same origin (one container for the public demo). Cache Components and Partial Prefetching are not
// supported with static exports, and every page loads its data in the browser anyway.
const staticExport = process.env.STATIC_EXPORT === "1";

const nextConfig: NextConfig = {
  ...(staticExport ? { output: "export" as const, trailingSlash: true } : {}),
  cacheComponents: !staticExport,
  partialPrefetching: !staticExport,
  devIndicators: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
