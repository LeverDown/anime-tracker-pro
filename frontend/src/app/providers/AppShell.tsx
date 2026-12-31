"use client";

import React, { useEffect, useContext, useCallback, JSX, useState } from 'react';
import { usePathname } from 'next/navigation';
import { AuthProvider, AuthContext } from '../AuthContext';
import { BACKEND_URL } from '@/api/client';
import { Navbar } from '@/components/Navbar';
import { PageTransition } from '@/components/UI/PageTransition';
import { hexToHSL } from '@/utils/color';
import { getUserProfile, getUserThemeSelection } from '@/api/user';
import { IntelProvider } from '@/context/IntelContext';
import QueryProvider from './QueryProvider';

function ThemeManager({ children }: { children: React.ReactNode }): JSX.Element {
  const auth = useContext(AuthContext);
  const user = auth?.user;

  const applyTheme = useCallback((color: string, banner?: string | null): void => {
    if (color) {
      document.documentElement.style.setProperty('--primary-color', color);

      // Calculate HSL for Tactical HUD sync (Modern Space-Separated Syntax)
      const hsl = hexToHSL(color);
      if (hsl) {
        document.documentElement.style.setProperty('--primary-hsl', `${hsl.h} ${hsl.s}% ${hsl.l}%`);
      }
    }
    if (banner) {
      const base = banner.startsWith('/') ? `${BACKEND_URL}${banner}` : banner;
      const fullUrl = `${base}?t=${Date.now()}`;
      document.documentElement.style.setProperty('--custom-bg', `url(${fullUrl})`);
      if (user) localStorage.setItem(`theme_bg_${user}`, banner);
    } else if (banner === '' || banner === null) {
      document.documentElement.style.setProperty('--custom-bg', 'none');
      if (user) localStorage.removeItem(`theme_bg_${user}`);
    }
    if (color && user) localStorage.setItem(`theme_color_${user}`, color);
  }, [user]);

  useEffect(() => {
    if (user) {
      const cachedColor = localStorage.getItem(`theme_color_${user}`);
      const cachedBg = localStorage.getItem(`theme_bg_${user}`);

      try {
        const rawPrefs = localStorage.getItem(`ui_prefs_${user}`);
        if (rawPrefs) {
          const prefs = JSON.parse(rawPrefs);
          if (typeof prefs.glassmorphism === 'boolean') {
            document.documentElement.style.setProperty('--glass-bg', prefs.glassmorphism ? 'rgba(21, 31, 46, 0.7)' : '#151f2e');
          }
          if (typeof prefs.scanAnimations === 'boolean') {
            document.documentElement.style.setProperty('--scan-line-opacity', prefs.scanAnimations ? '0.1' : '0');
          }
          if (typeof prefs.parallax === 'boolean') {
            document.documentElement.style.setProperty('--parallax-attachment', prefs.parallax ? 'scroll' : 'fixed');
          }
        }
      } catch {}

      if (cachedColor || cachedBg) {
        applyTheme(cachedColor || '#ff0055', cachedBg || undefined);
      }

      const loadThemeProtocol = async () => {
        try {
          const [data, pr] = await Promise.all([
            getUserThemeSelection(user),
            getUserProfile(user),
          ]);
          const sel = data.selection;
          const RDS_PRESETS: Record<string, string> = {
            NEURAL_DARK: '#ff2d55',
            CRYOGENIC: '#00d4ff',
            SPECTRAL: '#ff6a00',
            EUPHORIC: '#b44fff',
            OVERRIDE: '#39ff14',
            HAZARD: '#ffaa00',
            'Dark': '#ff2d55', 'Winter': '#00d4ff', 'Halloween': '#ff6a00', 'White': '#b44fff', 'Custom': '#39ff14'
          };

          const resolvedColor = (sel && sel !== 'OVERRIDE' && sel !== 'Custom')
            ? (RDS_PRESETS[sel] || '#ff2d55')
            : (pr.theme_color || '#ff2d55');
          applyTheme(resolvedColor, pr.atmosphere_url || '');
        } catch {
          try {
            const pr = await getUserProfile(user);
            if (pr.theme_color) applyTheme(pr.theme_color, pr.atmosphere_url || '');
          } catch (nestedErr) {
            console.error("PROTOCOL_ERROR // THEME_SYNC_TERMINATED:", nestedErr);
          }
        }
      };

      loadThemeProtocol();
    } else {
      applyTheme('#ff0055', '');
      document.documentElement.style.setProperty('--custom-bg', 'none');
    }
  }, [user, applyTheme]);

  return <>{children}</>;
}

const ROUTE_ORDER = [
  '/',
  '/discover',
  '/top',
  '/seasonal',
  '/schedule',
  '/community',
  '/collection',
  '/backlog',
  '/stats',
  '/settings',
];

export function AppShell({ children }: { children: React.ReactNode }): JSX.Element {
  const pathname = usePathname() || '/';
  const isAuthPage = pathname === '/';
  const [prevPathname, setPrevPathname] = useState(pathname);
  const [direction, setDirection] = useState<1 | -1>(1);

  if (pathname !== prevPathname) {
    const currentIdx = ROUTE_ORDER.indexOf(pathname);
    const prevIdx = ROUTE_ORDER.indexOf(prevPathname);

    if (currentIdx !== -1 && prevIdx !== -1 && currentIdx !== prevIdx) {
      setDirection(currentIdx > prevIdx ? 1 : -1);
    }
    setPrevPathname(pathname);
  }

  return (
    <QueryProvider>
      <AuthProvider>
        <ThemeManager>
          <IntelProvider>
            <div style={{ display: 'flex', flexDirection: 'column', width: '100%', minHeight: '100vh' }}>
              {!isAuthPage && <Navbar />}
              <main
                style={{
                  marginTop: isAuthPage ? 0 : '52px',
                  padding: isAuthPage ? 0 : '12px 18px',
                  flex: 1,
                  minWidth: 0,
                  position: 'relative',
                }}
              >
                <PageTransition
                  transitionKey={pathname}
                  variant={isAuthPage ? 'fade' : 'slide'}
                  direction={direction}
                >
                  {children}
                </PageTransition>
              </main>
            </div>
          </IntelProvider>
        </ThemeManager>
      </AuthProvider>
    </QueryProvider>
  );
}
