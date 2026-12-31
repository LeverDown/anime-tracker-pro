"use client";

import React, { useEffect } from 'react';
import Link from 'next/link';
import * as Sentry from '@sentry/nextjs';

export default function ErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    Sentry.captureException(error);
  }, [error]);

  return (
    <div
      role="alert"
      className="rds-hatch"
      style={{
        minHeight: 'calc(100vh - 100px)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '24px 16px',
      }}
    >
      <div
        style={{
          width: '100%',
          maxWidth: '520px',
          background: 'var(--hud-topbar-bg)',
          border: '1px solid var(--hud-footer-border)',
          padding: '28px 24px',
          fontFamily: 'var(--font-mono)',
          display: 'flex',
          flexDirection: 'column',
          gap: '14px',
        }}
      >
        <div
          style={{
            fontSize: '11px',
            fontWeight: 900,
            letterSpacing: '0.16em',
            color: 'var(--danger, #ef4444)',
          }}
        >
          SECTOR_FAULT // UNEXPECTED_ERROR
        </div>

        <h1
          style={{
            fontSize: '20px',
            fontWeight: 900,
            color: 'var(--text-main)',
            margin: 0,
            letterSpacing: '0.04em',
          }}
        >
          Something went wrong loading this view.
        </h1>

        <p
          style={{
            fontSize: '12px',
            color: 'var(--text-dim)',
            margin: 0,
            lineHeight: 1.6,
          }}
        >
          An unexpected client error interrupted rendering. You can retry loading this route or return to a safe sector.
        </p>

        {error?.digest && (
          <div style={{ fontSize: '10px', color: 'var(--text-dark)' }}>
            DIGEST // {error.digest}
          </div>
        )}

        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '10px', marginTop: '6px' }}>
          <button
            type="button"
            onClick={() => reset()}
            style={{
              minHeight: '44px',
              padding: '0 18px',
              background: 'var(--primary-color)',
              color: '#fff',
              border: 'none',
              fontFamily: 'inherit',
              fontSize: '11px',
              fontWeight: 900,
              letterSpacing: '0.1em',
              cursor: 'pointer',
            }}
          >
            RETRY //
          </button>

          <Link
            href="/discover"
            style={{
              minHeight: '44px',
              padding: '0 18px',
              display: 'inline-flex',
              alignItems: 'center',
              background: 'transparent',
              color: 'var(--text-main)',
              border: '1px solid var(--hud-footer-border)',
              textDecoration: 'none',
              fontSize: '11px',
              fontWeight: 800,
              letterSpacing: '0.08em',
            }}
          >
            DISCOVER
          </Link>
        </div>
      </div>
    </div>
  );
}
