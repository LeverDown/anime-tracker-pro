import { useState, useCallback, useSyncExternalStore } from 'react';
import { useUpdateWatchRate } from '@/hooks/useBacklog';

const STORAGE_KEY = 'anihub-watch-rate';
const DEFAULT_RATE = 3;

const emptySubscribe = () => () => {};

function getLocalWatchRateSnapshot(): number | null {
  try {
    const stored = localStorage.getItem(STORAGE_KEY);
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

export function useWatchRate(serverRate?: number) {
  const hydratedLocalRate = useSyncExternalStore(
    emptySubscribe,
    getLocalWatchRateSnapshot,
    getServerSnapshot
  );
  const [overrideRate, setOverrideRate] = useState<number | null>(null);

  const { mutate: syncToServer } = useUpdateWatchRate();

  const watchRate = overrideRate ?? hydratedLocalRate ?? serverRate ?? DEFAULT_RATE;

  const setWatchRate = useCallback((rate: number) => {
    const clamped = Math.max(1, Math.min(50, rate));
    setOverrideRate(clamped);
    if (typeof window !== 'undefined') {
      try {
        localStorage.setItem(STORAGE_KEY, String(clamped)); // optimistic local
      } catch {}
    }
    syncToServer(clamped);                               // async server sync
  }, [syncToServer]);

  return { watchRate, setWatchRate };
}
