import { withSentryConfig } from '@sentry/nextjs';
import type { NextConfig } from "next";

const rawApiUrl = process.env.NEXT_PUBLIC_API_URL?.trim() || '';
const rawProxyTarget = (
  process.env.BACKEND_PROXY_TARGET ||
  process.env.INTERNAL_API_URL ||
  ''
).trim();

const backendProxyOrigin = rawProxyTarget
  .replace(/\/api\/?$/, '')
  .replace(/\/$/, '');

const requiresProxyRewrite = !rawApiUrl || rawApiUrl.startsWith('/');

if (backendProxyOrigin && !/^https?:\/\//i.test(backendProxyOrigin)) {
  throw new Error(
    `Invalid BACKEND_PROXY_TARGET/INTERNAL_API_URL "${rawProxyTarget}": must start with http:// or https://`
  );
}

const nextConfig: NextConfig = {
  output: 'standalone',
  reactCompiler: true,
  images: {
    remotePatterns: [
      { protocol: 'https', hostname: 's4.anilist.co' },
      { protocol: 'https', hostname: 'cdn.myanimelist.net' },
      { protocol: 'https', hostname: 'media.kitsu.io' }
    ],
  },
  async rewrites() {
    if (!backendProxyOrigin) {
      if (process.env.NODE_ENV === 'production' && requiresProxyRewrite) {
        throw new Error(
          'Missing BACKEND_PROXY_TARGET (or INTERNAL_API_URL) for Next.js /api and /uploads rewrites.'
        );
      }
      return { afterFiles: [] };
    }
    return {
      afterFiles: [
        {
          source: '/api/:path*',
          destination: `${backendProxyOrigin}/api/:path*`,
        },
        {
          source: '/uploads/:path*',
          destination: `${backendProxyOrigin}/uploads/:path*`,
        },
      ],
    };
  },
};

export default withSentryConfig(nextConfig, {
  // For all available options, see:
  // https://www.npmjs.com/package/@sentry/webpack-plugin#options

  org: "thevelvetroom-qz",

  project: "javascript-nextjs",

  // Only print logs for uploading source maps in CI
  silent: !process.env.CI,

  // For all available options, see:
  // https://docs.sentry.io/platforms/javascript/guides/nextjs/manual-setup/

  // Upload a larger set of source maps for prettier stack traces (increases build time)
  widenClientFileUpload: true,

  // Uncomment to route browser requests to Sentry through a Next.js rewrite to circumvent ad-blockers.
  // This can increase your server load as well as your hosting bill.
  // Note: Check that the configured route will not match with your Next.js middleware, otherwise reporting of client-
  // side errors will fail.
  // tunnelRoute: "/monitoring",

  webpack: {
    // Enables automatic instrumentation of Vercel Cron Monitors. (Does not yet work with App Router route handlers.)
    // See the following for more information:
    // https://docs.sentry.io/product/crons/
    // https://vercel.com/docs/cron-jobs
    automaticVercelMonitors: true,

    // Tree-shaking options for reducing bundle size
    treeshake: {
      // Automatically tree-shake Sentry logger statements to reduce bundle size
      removeDebugLogging: true,
    },
  },
});
