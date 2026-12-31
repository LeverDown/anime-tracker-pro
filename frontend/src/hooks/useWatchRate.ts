import { useState, useCallback, useEffect, useRef, useSyncExternalStore } from 'react';
import { useUpdateWatchRate } from '@/hooks/useBacklog';

const STORAGE_PREFIX = 'anihub-watch-rate:';
const DEFAULT_RATE = 3;
const DEBOUNCE_MS = 350;

const emptySubscribe = () => () => {};

function getStorageKey(username?: string | null): string | null {
  const normalized = username?.trim().toLowerCase();
  return normalized ? `${STORAGE_PREFIX}${normalized}` : null;
}

function getLocalWatchRateSnapshot(storageKey: string | null): number | null {
  if (!storageKey || typeof window === 'undefined') return null;
  try {
    const stored = localStorage.getItem(storageKey);
    if (!stored) return null;
    const parsed = parseInt(stored, 10);
    return Number.isFinite(parsed) ? Math.max(1, Math.min(50, parsed)) : null;
  } catch {
    return null;
  }
}

function getServerSnapshot(): number | null {
  return null;
}

export function useWatchRate(serverRate?: number, username?: string | null) {
  const normalizedUser = username?.trim().toLowerCase() || '';
  const storageKey = getStorageKey(normalizedUser);
  const hydratedLocalRate = useSyncExternalStore(
    emptySubscribe,
    () => getLocalWatchRateSnapshot(storageKey),
    getServerSnapshot
  );
  const [pendingEdit, setPendingEdit] = useState<{ username: string; rate: number } | null>(null);
  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const { mutate: syncToServer } = useUpdateWatchRate();

  useEffect(() => {
    return () => {
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
    };
  }, [normalizedUser]);

  // Server value is authoritative; user-scoped localStorage is only a pre-fetch fallback.
  const activePending = pendingEdit && pendingEdit.username === normalizedUser ? pendingEdit.rate : null;
  const authoritativeServerRate =
    typeof serverRate === 'number' && Number.isFinite(serverRate)
      ? Math.max(1, Math.min(50, Math.round(serverRate)))
      : undefined;

  const watchRate = activePending ?? authoritativeServerRate ?? hydratedLocalRate ?? DEFAULT_RATE;

  const setWatchRate = useCallback((rate: number) => {
    if (!Number.isFinite(rate)) return;
    const clamped = Math.max(1, Math.min(50, Math.round(rate)));
    setPendingEdit({ username: normalizedUser, rate: clamped });

    if (storageKey && typeof window !== 'undefined') {
      try {
        localStorage.setItem(storageKey, String(clamped));
      } catch {}
    }

    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
    }
    debounceTimerRef.current = setTimeout(() => {
      debounceTimerRef.current = null;
      syncToServer(clamped, {
        onSuccess: () => {
          setPendingEdit((curr) =>
            curr && curr.username === normalizedUser && curr.rate === clamped ? null : curr
          );
        },
        onError: () => {
          setPendingEdit((curr) =>
            curr && curr.username === normalizedUser && curr.rate === clamped ? null : curr
          );
          if (storageKey && typeof window !== 'undefined') {
            try {
              if (authoritativeServerRate !== undefined) {
                localStorage.setItem(storageKey, String(authoritativeServerRate));
              } else {
                localStorage.removeItem(storageKey);
              }
            } catch {}
          }
        },
      });
    }, DEBOUNCE_MS);
  }, [authoritativeServerRate, normalizedUser, storageKey, syncToServer]);

  return { watchRate, setWatchRate };
}
