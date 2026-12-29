import { useEffect, useRef, useState, useCallback } from 'react';
import { BACKEND_URL } from '../api/client';

export interface AlertEventData {
  anime_id: number;
  title: string;
  episode: number;
  airing_at: number;
  cover_image: string;
}

const BASE_RETRY_MS = 5_000;
const MAX_RETRY_MS  = 300_000; // 5 minutes

export const useAlertsSSE = (enabled: boolean, onAlert?: (alert: AlertEventData) => void) => {
  const eventSourceRef = useRef<EventSource | null>(null);
  const retryTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const retryDelayRef   = useRef<number>(BASE_RETRY_MS);
  const [lastAlert, setLastAlert] = useState<AlertEventData | null>(null);
  const connectRef      = useRef<() => void>(() => {});
  const onAlertRef      = useRef(onAlert);

  useEffect(() => {
    onAlertRef.current = onAlert;
  }, [onAlert]);

  const cleanup = useCallback(() => {
    if (retryTimeoutRef.current) {
      clearTimeout(retryTimeoutRef.current);
      retryTimeoutRef.current = null;
    }
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
  }, []);

  const connect = useCallback(() => {
    if (!enabled || typeof window === 'undefined') return;

    cleanup();

    const url = `${BACKEND_URL}/api/events/alerts`;
    const es  = new EventSource(url, { withCredentials: true });

    es.addEventListener('airing_alert', (e: MessageEvent) => {
      try {
        const data = JSON.parse(e.data);
        setLastAlert(data);
        onAlertRef.current?.(data);
        // Reset backoff on successful message
        retryDelayRef.current = BASE_RETRY_MS;
      } catch (err) {
        console.error('[SSE] Failed to parse airing_alert event', err);
      }
    });

    es.onopen = () => {
      retryDelayRef.current = BASE_RETRY_MS;
    };

    es.onerror = () => {
      es.close();
      eventSourceRef.current = null;
      if (!enabled) return;
      // Exponential backoff with jitter
      const jitter   = Math.random() * 1000;
      const nextDelay = Math.min(retryDelayRef.current * 2, MAX_RETRY_MS) + jitter;
      retryDelayRef.current = nextDelay;
      console.warn(`[SSE] Connection lost — reconnecting in ${Math.round(nextDelay / 1000)}s`);
      retryTimeoutRef.current = setTimeout(() => {
        connectRef.current();
      }, nextDelay);
    };

    eventSourceRef.current = es;
  }, [enabled, cleanup]);

  useEffect(() => {
    connectRef.current = connect;
  }, [connect]);

  useEffect(() => {
    connect();
    return cleanup;
  }, [connect, cleanup]);

  return { lastAlert };
};
