"use client";
import React, { createContext, useState, useEffect, ReactNode, JSX } from 'react';
import { useRouter } from 'next/navigation';
import { useQueryClient } from '@tanstack/react-query';
import axios from 'axios';
import api from '@/api/client';

interface AuthContextType {
  user: string | null;
  login: (username: string) => void;
  logout: () => Promise<void>;
  loading: boolean;
}

export const AuthContext = createContext<AuthContextType | null>(null);

/**
 * AuthProvider Protocol — v2.1 (Resilient Session Hydration)
 * Synchronizes local session state with backend identity registries without dropping
 * users on transient network errors.
 */
export const AuthProvider = ({ children }: { children: ReactNode }): JSX.Element => {
  const [user, setUser] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const queryClient = useQueryClient();
  const router = useRouter();

  useEffect(() => {
    let active = true;

    const handleAuthExpired = () => {
      if (!active) return;
      localStorage.removeItem("username");
      setUser(null);
    };

    window.addEventListener('anihub:auth-expired', handleAuthExpired);

    const hydrateSession = async () => {
      const saved = localStorage.getItem("username");
      let activeUser: string | null = null;
      try {
        if (saved) {
          try {
            const res = await api.post<{ username?: string }>('/auth/refresh');
            const canonicalUser = res.data?.username || saved;
            if (canonicalUser !== saved) {
              localStorage.setItem("username", canonicalUser);
            }
            activeUser = canonicalUser;
          } catch (err) {
            const status = axios.isAxiosError(err) ? err.response?.status : undefined;
            if (status === 401 || status === 403) {
              localStorage.removeItem("username");
              activeUser = null;
            } else {
              // Preserve local identity during network outages or 5xx restarts
              activeUser = saved;
            }
          }

          if (active && activeUser) {
            setUser(activeUser);
            const themeBg = localStorage.getItem(`theme_bg_${activeUser}`);
            const themeColor = localStorage.getItem(`theme_color_${activeUser}`);
            if (themeBg) document.documentElement.style.setProperty('--custom-bg', `url(${themeBg})`);
            if (themeColor) {
              document.documentElement.style.setProperty('--primary-color', themeColor);
              import('@/utils/color').then(({ hexToHSL }) => {
                const hsl = hexToHSL(themeColor);
                if (hsl) {
                  document.documentElement.style.setProperty('--primary-hsl', `${hsl.h} ${hsl.s}% ${hsl.l}%`);
                }
              });
            }
          } else if (active) {
            setUser(null);
          }
        }
      } finally {
        if (active) {
          setLoading(false);
        }
      }
    };

    hydrateSession();

    return () => {
      active = false;
      window.removeEventListener('anihub:auth-expired', handleAuthExpired);
    };
  }, []);

  const login = React.useCallback((username: string): void => {
    localStorage.setItem("username", username);
    setUser(username);
  }, []);

  const logout = React.useCallback(async (): Promise<void> => {
    try {
      await api.post('/auth/logout');
    } catch {
      // Always clear local session even if the server request fails
    }
    localStorage.removeItem("username");
    localStorage.removeItem("dismissed_alerts_v2");
    await queryClient.cancelQueries();
    queryClient.clear();
    setUser(null);
    // Reset theme to default
    document.documentElement.style.setProperty('--primary-color', '#ff0055');
    document.documentElement.style.setProperty('--custom-bg', 'none');
    router.replace('/');
  }, [queryClient, router]);

  const value = React.useMemo(() => ({
    user,
    login,
    logout,
    loading
  }), [user, loading, login, logout]);

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
};
