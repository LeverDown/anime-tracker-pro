"use client";
import React, { createContext, useState, useCallback, useContext, useEffect } from 'react';
import { AuthContext } from '@/app/AuthContext';
import { useAlertsSSE } from '@/lib/useAlertsSSE';

const readAiringAlertsEnabled = (userId: string | null): boolean => {
  try {
    if (typeof window === 'undefined' || !userId) return true;
    const raw = localStorage.getItem(`notifications_${userId}`);
    if (!raw) return true;
    const parsed = JSON.parse(raw);
    return parsed?.airingAlerts !== false;
  } catch {
    return true;
  }
};

export interface AiringEpisode {
  id: number;
  title: string;
  episode: number;
  airingAt: number;
  thumbnail: string;
}

interface IntelContextType {
  upcomingEpisodes: AiringEpisode[];
  unreadCount: number;
  dismissAlert: (id: number, episode: number) => void;
  clearUnread: () => void;
  clearAlerts: () => void;
}

export const IntelContext = createContext<IntelContextType | undefined>(undefined);

// ── Persistent storage helpers scoped by user ─────────────────────────────────

const dismissedStorageKey = (userId: string | null): string =>
  userId ? `dismissed_alerts_v2_${userId.toLowerCase()}` : 'dismissed_alerts_v2';

/** Returns a Set of "<anime_id>_ep<episode>" strings that have been dismissed. */
const getDismissed = (userId: string | null): Set<string> => {
  try {
    if (typeof window === 'undefined' || !userId) return new Set();
    const raw = localStorage.getItem(dismissedStorageKey(userId));
    return raw ? new Set(JSON.parse(raw)) : new Set();
  } catch {
    return new Set();
  }
};

const addDismissed = (userId: string | null, key: string): void => {
  try {
    if (typeof window === 'undefined' || !userId) return;
    const current = getDismissed(userId);
    current.add(key);
    const entries = Array.from(current).slice(-500);
    localStorage.setItem(dismissedStorageKey(userId), JSON.stringify(entries));
  } catch {}
};

// ── User-keyed inner provider (auto-resets state cleanly on user change) ──────

const IntelUserSessionProvider: React.FC<{
  userId: string | null;
  enabled: boolean;
  children: React.ReactNode;
}> = ({ userId, enabled, children }) => {
  const [alertState, setAlertState] = useState<{
    episodes: AiringEpisode[];
    unread: number;
  }>({
    episodes: [],
    unread: 0,
  });

  const handleAlert = useCallback((alert: { anime_id: number; title: string; episode: number; airing_at: number; cover_image: string }) => {
    if (!userId) return;
    const dismissKey = `${alert.anime_id}_ep${alert.episode}`;
    if (getDismissed(userId).has(dismissKey)) return;

    setAlertState(prev => {
      if (prev.episodes.find(ep => ep.id === alert.anime_id && ep.episode === alert.episode)) {
        return prev;
      }
      return {
        episodes: [
          ...prev.episodes,
          {
            id:        alert.anime_id,
            title:     alert.title,
            episode:   alert.episode,
            airingAt:  alert.airing_at,
            thumbnail: alert.cover_image,
          },
        ],
        unread: prev.unread + 1,
      };
    });
  }, [userId]);

  useAlertsSSE(enabled, handleAlert);

  const dismissAlert = useCallback((id: number, episode: number) => {
    setAlertState(prev => ({
      ...prev,
      episodes: prev.episodes.filter(ep => !(ep.id === id && ep.episode === episode)),
    }));
    addDismissed(userId, `${id}_ep${episode}`);
  }, [userId]);

  const clearUnread = useCallback(() => {
    setAlertState(prev => ({ ...prev, unread: 0 }));
  }, []);

  const clearAlerts = useCallback(() => {
    setAlertState({ episodes: [], unread: 0 });
    try {
      if (typeof window !== 'undefined' && userId) {
        localStorage.removeItem(dismissedStorageKey(userId));
      }
    } catch {}
  }, [userId]);

  return (
    <IntelContext.Provider
      value={{
        upcomingEpisodes: userId ? alertState.episodes : [],
        unreadCount: userId ? alertState.unread : 0,
        dismissAlert,
        clearUnread,
        clearAlerts,
      }}
    >
      {children}
    </IntelContext.Provider>
  );
};

// ── Provider ──────────────────────────────────────────────────────────────────

export const IntelProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const auth        = useContext(AuthContext);
  const userId      = auth?.user ?? null;
  const authLoading = auth?.loading ?? true;
  const [, setPrefsRevision] = useState(0);

  useEffect(() => {
    const onPrefsUpdated = () => setPrefsRevision((rev) => rev + 1);
    window.addEventListener('anihub:prefs-updated', onPrefsUpdated);
    return () => window.removeEventListener('anihub:prefs-updated', onPrefsUpdated);
  }, []);

  const airingAlertsEnabled = readAiringAlertsEnabled(userId);
  const enabled = Boolean(userId && !authLoading && airingAlertsEnabled);

  return (
    <IntelUserSessionProvider key={userId ?? '__anonymous__'} userId={userId} enabled={enabled}>
      {children}
    </IntelUserSessionProvider>
  );
};
