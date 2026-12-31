import Link from 'next/link';
import type { Metadata } from 'next';

export const metadata: Metadata = {
  title: '404 — Page Not Found',
};

export default function NotFoundPage() {
  return (
    <div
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
            letterSpacing: '0.18em',
            color: 'var(--primary-color)',
          }}
        >
          ERROR_404 // SECTOR_NOT_FOUND
        </div>

        <h1
          style={{
            fontSize: '22px',
            fontWeight: 900,
            color: 'var(--text-main)',
            margin: 0,
            letterSpacing: '0.04em',
          }}
        >
          The requested page does not exist.
        </h1>

        <p
          style={{
            fontSize: '12px',
            color: 'var(--text-dim)',
            margin: 0,
            lineHeight: 1.6,
          }}
        >
          Check the address or jump back to an active section of AniHub.
        </p>

        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '10px', marginTop: '6px' }}>
          <Link
            href="/discover"
            style={{
              minHeight: '44px',
              padding: '0 18px',
              display: 'inline-flex',
              alignItems: 'center',
              background: 'var(--primary-color)',
              color: '#fff',
              textDecoration: 'none',
              fontSize: '11px',
              fontWeight: 900,
              letterSpacing: '0.1em',
            }}
          >
            DISCOVER //
          </Link>

          <Link
            href="/collection"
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
            COLLECTION
          </Link>

          <Link
            href="/"
            style={{
              minHeight: '44px',
              padding: '0 18px',
              display: 'inline-flex',
              alignItems: 'center',
              background: 'transparent',
              color: 'var(--text-dim)',
              border: '1px solid var(--hud-footer-border)',
              textDecoration: 'none',
              fontSize: '11px',
              fontWeight: 800,
              letterSpacing: '0.08em',
            }}
          >
            HOME
          </Link>
        </div>
      </div>
    </div>
  );
}
