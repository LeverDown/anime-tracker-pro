"use client";
import React, { createContext, useState, useEffect, useCallback, useContext } from 'react';
import { AuthContext } from '@/app/AuthContext';
import { useAlertsSSE } from '@/lib/useAlertsSSE';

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
}

export const IntelContext = createContext<IntelContextType | undefined>(undefined);

// ── Persistent storage helpers ────────────────────────────────────────────────

/** Returns a Set of "<anime_id>_ep<episode>" strings that have been dismissed. */
const getDismissed = (): Set<string> => {
  try {
    if (typeof window === 'undefined') return new Set();
    const raw = localStorage.getItem('dismissed_alerts_v2');
    return raw ? new Set(JSON.parse(raw)) : new Set();
  } catch {
    return new Set();
  }
};

const addDismissed = (key: string): void => {
  try {
    if (typeof window === 'undefined') return;
    const current = getDismissed();
    current.add(key);
    // Keep at most 500 entries to avoid bloat
    const entries = Array.from(current).slice(-500);
    localStorage.setItem('dismissed_alerts_v2', JSON.stringify(entries));
  } catch {}
};

// ── Provider ──────────────────────────────────────────────────────────────────

export const IntelProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const auth   = useContext(AuthContext);
  const userId = auth?.user ?? null;

  const [upcomingEpisodes, setUpcomingEpisodes] = useState<AiringEpisode[]>([]);
  const [unreadCount,      setUnreadCount]      = useState<number>(0);

  const handleAlert = useCallback((alert: { anime_id: number; title: string; episode: number; airing_at: number; cover_image: string }) => {
    const dismissKey = `${alert.anime_id}_ep${alert.episode}`;
    if (getDismissed().has(dismissKey)) return;

    setUpcomingEpisodes(prev => {
      // De-duplicate: same show+episode already in list?
      if (prev.find(ep => ep.id === alert.anime_id && ep.episode === alert.episode)) return prev;
      return [...prev, {
        id:        alert.anime_id,
        title:     alert.title,
        episode:   alert.episode,
        airingAt:  alert.airing_at,
        thumbnail: alert.cover_image,
      }];
    });

    setUnreadCount(n => n + 1);
  }, []);

  const alertsEnabled = !!userId;
  useAlertsSSE(alertsEnabled, handleAlert);

  // ── Actions ──────────────────────────────────────────────────────────────────

  /** Removes a specific episode alert and persists the dismiss key. */
  const dismissAlert = useCallback((id: number, episode: number) => {
    setUpcomingEpisodes(prev => prev.filter(ep => !(ep.id === id && ep.episode === episode)));
    addDismissed(`${id}_ep${episode}`);
  }, []);

  /** Clears the unread badge without removing episodes from the panel. */
  const clearUnread = useCallback(() => {
    setUnreadCount(0);
  }, []);

  return (
    <IntelContext.Provider value={{ upcomingEpisodes, unreadCount, dismissAlert, clearUnread }}>
      {children}
    </IntelContext.Provider>
  );
};
